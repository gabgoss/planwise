#!/usr/bin/env python3
"""The checks of `plan_checks.py` on an id, a name or a placeholder that nothing defines. Each one warns.

* id-defined: an id such as `G7` that no item, fact, gate, claim, criterion, task, named part or file of the reads defines, or that two kinds of them
  define. It reports also the step label of a plugin handler, a rule number, a helper without code marks, and a label beside the id of a task, a
  session or a sprint that differs from its title. It calls lint Check 56 of `lint_gate_checks_plan.py` for the sessions with a fields copy, so an
  id that only the Master Plan or a design file defines is reported here.
* unknown-name: a name in code marks that no typed field of the plan and no file of the repositories holds. The message names a known name that differs
  by case or a few letters first, and such findings stand first. It reports also a config key that a step uses as a value. `git grep` reads the files,
  without the folder of the plans. A name in a file that a task reads or writes is known too, also when git ignores the file. When git cannot search, or
  nobody can read such a file, the check is incomplete.
* open-token: `NNN`, `XX`, `<name>` or a name in braces in a typed command, path or part. A search pattern and a name that the run fills are none.

`undefined_ids(texts, spec, *, root=None, more=(), lost=None)` returns [(the `Text`, the message)] of id-defined, without Check 56. `texts` is a list of `Text`
of `plan_texts.py`, also of a file that is no plan file, `spec` a merged spec, `root` the folder of the files that the tasks read, and `more` further
defined ids. The list `lost` gets why nobody could read a file of the reads. `open_tokens(text, command=False)` gives the placeholders of one text.

What it cannot see: an id that a text names without defining it in another file, an id of three letters or with a word in it, a wrong id that something
else defines, a name without an underscore, an inner capital or brackets, whether a name that the repository holds is the right one, and a name that only
a library defines.
"""

from __future__ import annotations

import sys

sys.dont_write_bytecode = True  # an installed plugin must not grow scripts/__pycache__

import builtins
import difflib
import functools
import keyword
import os
import re
import subprocess
from pathlib import Path

from lint_verification_gates import SEVERITY_WARNING
from plan_texts import FIELDS, TEXT_MOMENTS, sample, told
from plan_value_checks import clean_text, file_bytes

ID = r"[A-Z]{1,2}\d{1,3}"
MENTION = re.compile(rf"(?<![\w.\-/\\])({ID})(?![\w-]|\.\w)")
WHOLE_ID = re.compile(ID)
# Letters with a number that name something of the world, and the words beside others that do so.
COMMON = re.compile(r"H[1-6]|V\d+|L\d+|MD5|EC2|K8|X\d+|UTF\d+|S\d{1,3}")
BESIDE = ((re.compile(r"P\d"), re.compile(r"\b(?:priority|priorities|severity)\b", re.IGNORECASE)), (re.compile(r"Q[1-4]"), re.compile(r"\b(?:quarter|20\d\d)\b", re.IGNORECASE)),
          (re.compile(r"[A-Z]{1,2}\d{3}"), re.compile(r"\b(?:ruff|flake8|pylint|lint|noqa|error code)\b", re.IGNORECASE)), (re.compile(r"[A-Z]{1,2}\d{1,3}"), re.compile(r"\bcells?\b", re.IGNORECASE)))
CITED_ELSEWHERE = re.compile(r"`[^`]*(?:\.\w{1,5}|/)[^`]*`|\{(?:fact|claim|link):|\]\(|\b(?:handlers?|template)\b|(?<!\w)/\w+")
STEP_LABEL = re.compile(r"\bStep (\d+(?:\.\d+)?[a-z]?)(?![\w-]|\.\d)")
RULE_NUMBER = re.compile(r"\brule (?:no\.? ?|number |#)?(\d+)(?![\w-]|\.\d)", re.IGNORECASE)
HELPER = re.compile(r"\b(?:helper|function|script|method)(?: named| called)? ((?:[a-z]\w*_\w+|[a-z]\w*(?=\(\)))(?:\(\))?)(?![\w`/.-])")
PLACED = re.compile(r"(?<![\w-])((?:[A-Z][A-Z0-9]*(?:-META)?-)?S\d{2,}(?:-\d{2,}){0,2})(?![\w-])`?\s*(?:\((?P<round>[^()]{3,80})\)|[\"\u201c](?P<quote>[^\"\u201d]{3,80})[\"\u201d])")

SPAN = re.compile(r"(?<!`)`([^`\n]+)`(?!`)")
NAME = re.compile(r"[A-Za-z_]\w*(?:(?:\.|::)[A-Za-z_]\w*)*(?:\(\))?")
VALUE_USE = r"\b(?:pass(?:es)?|give[sn]?|hand(?:s|ed)?|supply|supplies|send(?:s)?|use[sd]?|insert(?:s)?|put(?:s)?|with)\b[^.;:]{0,30}?"
AS_VALUE = r"[^.;:]{0,20}?\b(?:to|as|into|for|in front of)\b"
KEY_WORDS = re.compile(r"\b(?:key|setting|option|config|field|entry|named|called)\b", re.IGNORECASE)

BRACED = re.compile(r"\{\{|\}\}|\$\{[^{}]*\}|\{([A-Za-z_][\w.<>-]*(?::[^{}\s]*)?)\}")
ANGLED = re.compile(r"(?<![<\w?])<(?!/)([A-Za-z][\w./|-]*(?: [\w-]+){0,4})>(?!>)")
BLANKS = re.compile(r"(?<![A-Za-z0-9])(?:S?X{2,}(?:-(?:X{2,}|Y{2,}|Z{2,}|N{2,}))*|N{2,}|S?NN(?:-NN)+)(?![A-Za-z0-9])")
SEARCHES = re.compile(r"(?:^|[|;&(]\s*)(?:git (?:-C \S+ )?grep|[ef]?grep|rg|sed|awk|perl|jq)\b")


LARGEST = 2_000_000  # the size in bytes from which on nobody reads a file


def _text_of(root, path, lost):
    """The text of a file that a task names, or "". `lost` gets why nobody can read a file that exists."""
    file = Path(root) / os.path.expanduser(path)
    try:
        if file.stat().st_size >= LARGEST:
            return ""
    except (OSError, ValueError):
        pass  # the reading tells why
    data, why = file_bytes(file)
    if why:
        lost.append(f"{path}, a file of a task, cannot be read: {why}")
    return data.decode("utf-8-sig", errors="replace") if data else ""


def _rows(obj, key):
    from scaffold_plan import _rows as rows
    return rows(obj, key) if isinstance(obj, dict) else []


def _sessions(spec):
    from plan_fields import _session_id
    return [(_session_id(sprint, session), sprint, session) for sprint in _rows(spec, "sprints") for session in _rows(sprint, "sessions")]


def _strings(value, around="", key=""):
    """(the list or the object around a key, the key, the text) for each text of a spec."""
    if isinstance(value, dict):
        for name, below in value.items():
            yield from _strings(below, key or around, name)
    elif isinstance(value, list):
        for below in value:
            yield from _strings(below, around, key)
    elif isinstance(value, str):
        yield around, key, value


# ---- id-defined

class _Defined:
    """What defines an id in the fields of a plan."""

    def __init__(self, spec, root, more):
        from plan_fields import SESSION_PREFIX_RE
        self.root, self.more, self.files, self.everywhere, self.lost = root, set(more), {}, {}, []
        self.sessions = {name: session for name, _sprint, session in _sessions(spec)}
        self.titles, self.own = {}, {name: {} for name in self.sessions}
        for key, kind in (("items", "an item"), ("facts", "a fact")):
            for row in _rows(spec, key):
                name = str(row.get("id") or "").strip()
                own = SESSION_PREFIX_RE.match(name)
                self._add(self.own.setdefault(own[1], {}) if own else self.everywhere, name[own.end():] if own else name, kind)
        for name, sprint, session in _sessions(spec):
            for gate in _rows(session, "gates"):
                self._add(self.own[name], str(gate.get("id") or "").strip(), "a gate")
            abbrev = f"{spec.get('abbrev')}{'-META' if spec.get('meta') else ''}-"
            self.titles[name.split("-")[0]] = [sprint.get("name"), sprint.get("purpose")]
            self.titles[name] = [session.get("name"), session.get("objective")]
            for task in _rows(session, "tasks"):
                if isinstance(task.get("number"), int):
                    self.titles[f"{name}-{task['number']:02d}"] = [task.get("title"), task.get("name")]
            self.titles.update({f"{abbrev}{place}": titles for place, titles in list(self.titles.items()) if place.startswith(name.split("-")[0])})
        # A name of a part, a path or a value is no definition that anybody typed as one, but a reader finds it there.
        self.named = {hit for around, key, text in _strings(spec) if f"{around}.{key}" not in FIELDS and key not in ("command", "covers", "checks") for hit in MENTION.findall(text)}
        self.tasks = {}

    @staticmethod
    def _add(held, name, kind):
        held.setdefault(name, []).append(kind)

    def kinds(self, name, record):
        """The kinds of the objects with this id that the reader of a text can mean."""
        found = [*self.everywhere.get(name, ())]
        found += self.own.get(record.session, {}).get(name, ()) if record.session else [kind for own in self.own.values() for kind in own.get(name, ())][:1]
        return found + self._of_task(record.task).get(name, []) if record.task else found or self._of_any_task(name)

    def _of_task(self, task):
        if id(task) not in self.tasks:
            from scaffold_plan import _criterion_id
            held = {}
            for k, claim in enumerate(_rows(task, "claims"), 1):
                self._add(held, str(claim.get("id") or f"K{k}").strip(), "a claim")
            for criterion in _rows(task, "criteria"):
                self._add(held, str(_criterion_id(criterion, task)).strip(), "a criterion")
            self.tasks[id(task)] = held
        return self.tasks[id(task)]

    def _of_any_task(self, name):
        return next((held for session in self.sessions.values() for task in _rows(session, "tasks") if (held := self._of_task(task).get(name))), [])

    def reads(self, record):
        """The lines of each file that the task of a text reads. A text of a session or a plan has the reads of its tasks."""
        if not self.root:
            return []
        from scaffold_plan import _is_text, plain_path
        rows = [record.task] if record.task else [task for name, session in self.sessions.items() if record.session in ("", name) for task in _rows(session, "tasks")]
        paths = dict.fromkeys(str(plain_path(read["path"])).replace("\\", "/") for task in rows for step in _rows(task, "steps") for read in _rows(step, "reads") if _is_text(read.get("path")))
        return [lines for path in paths if (lines := self._lines(path))]

    def _lines(self, path):
        if path not in self.files:
            self.files[path] = _text_of(self.root, path, self.lost).splitlines()
        return self.files[path]


def _defines(lines, name):
    from lint_gate_checks_plan import _defines_id
    return _defines_id(lines, re.escape(name)) or any(re.match(rf"#{{1,6}}\s+(?:\*\*)?{re.escape(name)}(?![\w-])", line, re.IGNORECASE) for line in lines)


@functools.lru_cache(maxsize=1)
def _handler_steps():
    """{the label of a step: the handler that has it}, for the labels with a letter or a point."""
    found = {}
    for path in sorted((Path(__file__).resolve().parent.parent / "handlers").glob("*.md")):
        for label in re.findall(r"^#{2,4} Step (\d+(?:\.\d+[a-z]?|[a-z]))(?![\w.])", path.read_text(encoding="utf-8", errors="replace"), re.MULTILINE):
            found.setdefault(label, path.name)
    return found


def _content(text):
    return {word.casefold().rstrip("s") for word in re.findall(r"[^\W\d_]{3,}", text or "")} - {"the", "and", "for", "with", "from"}


def _wrong_label(record, defined):
    """(the id, its label in the text, its title) for a label that is no title of its id but resembles it, or is the title of another one."""
    for hit in PLACED.finditer(record.text):
        titles = [title for title in defined.titles.get(hit[1], ()) if isinstance(title, str) and title.strip()]
        label = hit["round"] or hit["quote"]
        spelled = [" ".join(title.casefold().split()).rstrip(".") for title in titles]
        said = " ".join(label.casefold().split()).rstrip(".")
        if not titles or any(said in title or title in said for title in spelled) or any(_content(label) <= _content(title) for title in titles if _content(label)):
            continue
        others = {" ".join(title.casefold().split()).rstrip(".") for rows in defined.titles.values() for title in rows if isinstance(title, str)}
        if hit["quote"] or said in others or (label[:1].isupper() and _content(label) & set().union(*map(_content, titles))):
            return hit[1], label, titles[0]
    return None


def undefined_ids(texts, spec, *, root=None, more=(), lost=None):
    defined, found, near = _Defined(spec, root, more), [], {}
    for record in texts:
        near.setdefault(id(record.task) if record.task else record.file, []).append(f"## {record.text}" if record.kind == "heading" else record.text)
    seen = set()

    def written(name, record):
        """Whether the texts of the task or of the file, or a file that the task reads, define a name."""
        rows = [near[id(record.task) if record.task else record.file], *defined.reads(record)]
        return any(_defines([line.casefold() for line in lines] if name.islower() else lines, name) for lines in rows)

    known = {}
    for record in texts:
        if record.kind in ("callout", "code"):
            continue
        if not re.search(r"\d|\b(?:helper|function|script|method)\b", record.text, re.IGNORECASE):
            continue
        clean, said, open_ids = clean_text(record.text), [], []
        names = [*MENTION.findall(clean), *(span[1] for span in SPAN.finditer(record.text) if WHOLE_ID.fullmatch(span[1]) and re.search(r"\b(?:rule|gate|item|guard|decision|risk|criterion|claim|constraint) $", record.text[:span.start()], re.IGNORECASE))]
        for name in dict.fromkeys(names):
            kinds = defined.kinds(name, record)
            if len(kinds) > 1:
                said.append(f"{name} names {' and '.join(dict.fromkeys(kinds)) if len(set(kinds)) > 1 else f'{len(kinds)} entries, each {kinds[0]}'}. Give one of them another id")
                continue
            if kinds or name in defined.more or name in defined.named or COMMON.fullmatch(name) or any(form.fullmatch(name) and word.search(clean) for form, word in BESIDE):
                continue
            key = name, id(record.task) if record.task else record.file
            if key not in known:
                known[key] = written(name, record)
            if not known[key]:
                open_ids.append(name)
        if open_ids:
            said.append(f"nothing that the task lists defines {', '.join(open_ids)}. Type it as an item, name the file and the part that define it in `reads`, or write out what it says")
        for hit in STEP_LABEL.finditer(clean):
            if (handler := _handler_steps().get(hit[1])) and not CITED_ELSEWHERE.search(record.text):
                said.append(f"'{hit[0]}' is the label of a step in the plugin file handlers/{handler}. Name that file beside it, or give the own step another name")
        for hit in RULE_NUMBER.finditer(clean):
            if not CITED_ELSEWHERE.search(record.text) and not re.match(r"\s+(?:of|in|from|above|below)\b", clean[hit.end():]) and not written(f"rule {hit[1]}", record):
                said.append(f"nobody defines '{hit[0]}'. Name the file and the heading that hold it, or write out the rule")
        for hit in HELPER.finditer(clean):
            if (name := hit[1].removesuffix("()")) not in _typed_names(spec):
                said.append(f"no field of the plan names the helper {name}. Name its file, or type it as `new` of a change")
        if wrong := _wrong_label(record, defined):
            said.append(f"{wrong[0]} has the title '{wrong[2]}', and the text calls it '{wrong[1]}'. Write the title, or correct the id")
        if said and (record.file, record.field, record.text) not in seen:
            seen.add((record.file, record.field, record.text))
            found.append((record, ". ".join(said)))
    if lost is not None:
        lost += defined.lost
    return found


_NAMES = {}


def _typed_names(spec):
    """Each name in the typed fields of a plan that are no free text. The last plan stays in the memory."""
    if _NAMES.get("spec") is not spec:
        names = set()
        for around, key, text in _strings(spec):
            if f"{around}.{key}" not in FIELDS or key in ("answer", "given", "defect"):
                names.update(re.findall(r"[A-Za-z_]\w*", text))
                if key in ("id", "name", "ask"):
                    names.add(text.strip())
        _NAMES.update(spec=spec, names=names)
    return _NAMES["names"]


def _id_defined(plan):
    more = {str(gate.get("id")) for repo in _rows(plan.config or {}, "repos") for gate in _rows(repo, "gates")}
    more |= _plan_ids(plan)
    lost = []
    for record, message in undefined_ids(plan.texts, plan.spec, root=plan.root, more=more, lost=lost):
        yield told(plan, record, message)
    for why in lost:
        plan.incomplete(why)
    yield from _check_56(plan)


def _plan_ids(plan):
    """The ids that a table of the Master Plan or of a design file in the plan folder defines. Check 56 judges them."""
    from lint_gate_checks_plan import _DEFINING_FILE_NAME_RE, _master_plan_ids
    return plan._once("plan ids", lambda: {name for file in plan.tree.names if _DEFINING_FILE_NAME_RE.search(file) for name in _master_plan_ids(plan.tree.text(file).split("\n"))})


def _check_56(plan):
    """An id that only the Master Plan or a design file defines, in the task files of the sessions with a fields copy."""
    from lint_gate_checks_plan import _check56_plan_level_id_without_definition
    from lint_verification_gates import LintContext
    from plan_build import doc_id
    if not _plan_ids(plan):  # nobody needs the plan on the disk
        return
    folders = {own.folder: own for own in plan.sessions}
    for row in _check56_plan_level_id_without_definition(LintContext(plan.disk.folder, False)):
        name = plan.disk.name(row["file"])
        own = folders.get(name.rpartition("/")[0]) if name else None
        if own:
            ident = re.search(rf"plan-level id ({ID})", row["message"])
            yield plan.finding(f"{ident[1] if ident else 'an id'} is defined in a plan file that the runner does not read. Type it as an item that a step or a criterion of the task covers, or name the "
                               "file and the part in `reads`", command=row["command"], file=plan.tree.shown(name), line=row["line"], session=own.id, field=doc_id(name.rpartition("/")[2].replace("-META-", "-", 1)) or "")


# ---- unknown-name

@functools.lru_cache(maxsize=1)
def _config_keys():
    """The keys with an underscore of the config template, or none when nobody can read it."""
    try:
        text = (Path(__file__).resolve().parent.parent / "config.yaml.template").read_text(encoding="utf-8")
    except OSError:
        return frozenset()
    return frozenset(re.findall(r"^ *([a-z]+(?:_[a-z]+)+):", text, re.MULTILINE)) | {"plugin_root", "project_root"}


def _is_name(text):
    """Whether a span is a name of code: it has an underscore, an inner capital, a joint or brackets."""
    bare = text.removesuffix("()")
    return bool(NAME.fullmatch(text)) and (bare != text or "_" in bare.strip("_") or re.search(r"[a-z][A-Z]", bare)) and not re.search(r"\.(?:py|md|sh|js|ts|json|ya?ml|toml|txt|csv|html|css|ini|cfg|sql|ps1)$", bare)


def _last(name):
    """The last part of a name with joints, without its brackets."""
    return re.split(r"\.|::", name.removesuffix("()"))[-1]


def _is_known(name, known):
    """A name with joints is known when its last part is. The part in front of it can be a module or an object."""
    parts = re.split(r"\.|::", name.removesuffix("()"))
    return parts[-1] in known or parts[0] in sys.stdlib_module_names or hasattr(builtins, parts[-1]) or keyword.iskeyword(parts[-1])


def _grepped(plan, names, *flags):
    """Each of the names that a file of the repositories holds, as the file spells it. None when git cannot search."""
    from check_identifier_leaks import git_env
    from scaffold_plan import _is_text
    config = plan.config or {}
    folders = [plan.root, *(plan.root / os.path.expanduser(repo["path"]) for repo in _rows(config, "repos") if _is_text(repo.get("path")))]
    left_out = [Path(folder).resolve() for folder in (config.get("_plans_dir"), plan.tree.folder, plan.bodies_dir) if folder]
    found, words = set(), sorted(names)
    for folder in dict.fromkeys(folder.resolve() for folder in folders if folder.is_dir()):
        inside = [one.relative_to(folder).as_posix() for one in left_out if one != folder and one.is_relative_to(folder)]
        kind = "--untracked" if (folder / ".git").exists() else "--no-index"
        for k in range(0, len(words), 200):  # one pattern for many names, because git reads the files once for each pattern
            command = ["git", "-C", str(folder), "grep", kind, "-I", "-h", "-o", "-w", "-E", *flags, "-e", f"({'|'.join(words[k:k + 200])})", "--", ".", *(f":(exclude,literal){name}" for name in inside)]
            try:
                done = subprocess.run(command, capture_output=True, env=git_env(), check=False)
            except OSError:
                return None
            if done.returncode not in (0, 1):
                return None
            found.update(done.stdout.decode("utf-8", errors="replace").split())
    return found


def _names_of_files(plan):
    """Each name in the files that a task reads or writes. The own files of the plan are none, because they hold the sentences that the check reads."""
    from plan_fields import _plain
    from scaffold_plan import _file_key, _is_text
    rows = [(row, up) for _where, up, task in plan.tasks for row in (*_rows(task, "outputs"), *(read for step in _rows(task, "steps") for read in _rows(step, "reads")))]
    own = [Path(os.path.abspath(folder)) for folder in (plan.tree.folder, plan.bodies_dir) if folder]
    found, lost = set(), []
    for name in dict.fromkeys(_file_key(_plain(row["path"], up), up) for row, up in rows if _is_text(row.get("path"))):
        if "Outputs" in name.split("/") or not any(Path(os.path.abspath(plan.root / name)).is_relative_to(folder) for folder in own):
            found.update(re.findall(r"[A-Za-z_]\w*", _text_of(plan.root, name, lost)))
    for why in lost:
        plan.incomplete(why)
    return found


def _near(name, known):
    """The known name that differs by case, or by a few letters, or None."""
    lower = {one.casefold(): one for one in sorted(known)}
    if name.casefold() in lower:
        return lower[name.casefold()]
    close = difflib.get_close_matches(name, [one for one in known if abs(len(one) - len(name)) < 3 and len(one) > 4 and one[:1].casefold() == name[:1].casefold()], n=1, cutoff=0.85)
    return close[0] if close else None


def _key_as_value(record):
    """(the config key, whether it stands in a command) that a step uses as if it were the value."""
    text = record.text
    for key in _config_keys():
        if key not in text:
            continue
        spelled = rf"(?<![\w{{<$.-])`?{key}`?(?![\w}}>:=-])"
        if any(re.search(rf"(?<![\w{{<$./-]){key}[/\\]\w", span[1]) or re.search(rf"^\S+ .*(?<=\s){key}(?=\s|$)", span[1]) for span in SPAN.finditer(text)):
            return key
        if re.search(rf"{VALUE_USE}{spelled}{AS_VALUE}", text, re.IGNORECASE) and not KEY_WORDS.search(text):
            return key
    return None


def _unknown_name(plan):
    from render_rows import RUNTIME_NAME_RE
    known, asked, late = _typed_names(plan.spec), [], []
    if not _config_keys():
        plan.incomplete("nobody can read the file config.yaml.template of the plugin, which names the config keys")
    for record in plan.texts:
        in_step = record.kind.startswith(("steps.", "criteria.")) or (record.row and record.task)
        if in_step and (key := _key_as_value(record)):
            value = f"Write {{{key}}}" if RUNTIME_NAME_RE.fullmatch(key) else f"Type a fact with a command such as `grep '{key}:' planwise/config.yaml`, and write {{fact:<id>}}"
            yield told(plan, record, f"{key} is the name of a config key, and the program needs its value. {value}")
            continue
        if "`" in record.text and record.kind != "cases.given":
            names = [span[1] for span in SPAN.finditer(record.text) if _is_name(span[1]) and not _is_known(span[1], known)]
            asked += [(record, name) for name in dict.fromkeys(names) if name not in _config_keys()]
    if not asked:
        return
    held = _grepped(plan, {_last(name) for _record, name in asked})
    if held is None:
        plan.incomplete("git cannot search the files of the project")
        return
    lost = {bare for _record, name in asked if (bare := _last(name)) not in held}
    of_tasks = _names_of_files(plan) if lost else set()
    held, lost = held | of_tasks, lost - of_tasks
    cased = _grepped(plan, lost, "-i") or set() if lost else set()
    around = known | {word for word in of_tasks if len(word) > 4 and _is_name(word)}
    for record, name in asked:
        bare = _last(name)
        if bare in held:
            continue
        near = _near(bare, cased) or _near(bare, around)
        if near:
            yield told(plan, record, f"{near} is the known name, and the text says {name}. Correct the name, or type the new one as `new` of a change")
        else:
            late.append(told(plan, record, f"no fact, change, output or file of the repository holds {name}. Correct the name, or type it where the plan makes it"))
    yield from late


# ---- open-token

def open_tokens(text, command=False):
    """The placeholders of a text. In a command the quoted patterns of a search are left out."""
    from plan_fields import REFERENCE_RE
    from render_rows import RUNTIME_NAME_RE
    if command and SEARCHES.search(text):
        text = re.sub(r"'[^']*'|\"[^\"]*\"", " ", text)
    if command and "mktemp" in text:
        text = re.sub(r"X{3,}", " ", text)
    found = [hit[0] for hit in BRACED.finditer(text) if hit[1] and hit[1] != "base" and not re.match(r"(?:fact|claim|link):", hit[1]) and not REFERENCE_RE.match(hit[1]) and not RUNTIME_NAME_RE.fullmatch(hit[1])]
    return list(dict.fromkeys([*found, *(hit[0] for hit in ANGLED.finditer(text)), *(hit[0] for hit in BLANKS.finditer(text))]))


def _paths_and_parts(plan):
    """(the path of the field, its text, the session) of each path and part of the tasks."""
    from plan_checks import short
    from scaffold_plan import _located
    for where, up, task in plan.tasks:
        at, session = short(where), plan.session_of(up)
        rows = [(spot, out, ("path", "section")) for spot, out in _located(task, "outputs", at)]
        rows += [(f"{spot}", part, ("name",)) for own, out in _located(task, "outputs", at) for spot, part in _located(out, "holds", own)]
        rows += [(spot, read, ("path", "part")) for own, step in _located(task, "steps", at) for spot, read in _located(step, "reads", own)]
        rows += [(spot, row, ("path",)) for spot, row in _located(task, "untouched", at)]
        for spot, row, keys in rows:
            for key in keys:
                if isinstance(row.get(key), str):
                    yield f"{spot}.{key}", row[key], session


def _open_token(plan):
    names = {str(fact.get("id")).rpartition(".")[2] for fact in _rows(plan.spec, "facts")}
    rows = [(command.field, command.text, command.session, True) for command in plan.commands if command.kind != "gate"]
    for field, text, session, command in (*rows, *((*row, False) for row in _paths_and_parts(plan))):
        if found := open_tokens(text, command):
            bare = found[0].strip("{}<>")
            remedy = f"Write {{fact:{bare}}}" if bare in names else "Write the value, or type it as a fact and cite it as {fact:<id>}"
            yield plan.finding(f"{', '.join(found)} stands for a value that nobody fills in. {remedy}", command=text, field=field, session=session, **plan.place(session, text))


# ---- the list

def _step(text, **more):
    return sample({"steps": [{"text": text}]}, **more)


def _run(command):
    return sample({"steps": [{"text": "Count the rows.", "runs": [{"command": command}]}]})


_RULE = {"id": "G7", "kind": "rule", "statement": "Each row has a key."}

CHECKS = tuple({"id": name, "versions": (2,), "moments": TEXT_MOMENTS, "severity": SEVERITY_WARNING, "run": run, "bad": bad, "good": good} for name, run, bad, good in (
    ("id-defined", _id_defined, _step("Apply rule G7."), _step("Apply rule G7.", items=[_RULE])),
    ("unknown-name", _unknown_name, _step("Call `load_ledger_rows` once."), _step("Call `load_ledger_rows` once.", facts=[{"id": "loader", "kind": "name", "value": "load_ledger_rows", "from": "assumption"}])),
    ("open-token", _open_token, _run("wc -l docs/<name>.md"), _run("wc -l docs/rows.md")),
))
