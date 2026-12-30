#!/usr/bin/env python3
"""Test the examples of new behavior: the rule `cases` of `CHANGE_RULES` in `plan_change_rules.py`, and the reading of a design part.

What `_cases` asks for:

* A list of cases holds one that works and one that fails. The file of each test exists, or a task writes it.
* A setting has one case per value and one without the key. A `change setting`, and a change of code beside an effect of the kind
  `settings`, has a case with the opposite choice of a user.
* `design` names one design part. Its change has a case for each system of `runs-where`, and a test on a copy without the rule when
  the part is a `check`. With `design_parts` of `lint_spec`, some change takes each case of a part that several changes name.
* A design part with the answer `outside-target`: its code change has a case of the kind `fails` whose `given` is a path outside the
  folder of that answer. A NOTE says when the answer names no folder.

`derive` of `plan_fields.py` reads the design part of a change with `design_parts`, `parts_named`, `case_key` and `design_cases`.

What it cannot see: the values of a setting that `new` does not list; whether the input of a test comes from its real producer; and
whether a test writes to a stub.
"""

from __future__ import annotations

import sys

sys.dont_write_bytecode = True  # an installed plugin must not grow scripts/__pycache__

import os
import re
from pathlib import Path

import plan_questions
from plan_question_types import blank, labelled, read_table
from scaffold_plan import (
    _below,
    _file_key,
    _flat,
    _heading_words,
    _home_outputs,
    _is_code,
    _is_design,
    _is_path_word,
    _is_text,
    _is_texts,
    _located,
    _own_files,
    _plain_text,
    _plan_tasks,
    _quoted,
    _rows,
    _same_file,
    _state,
    _words_of,
    _work_folder,
)

# ---- the design part of a change

def design_parts(plan, root):
    """[(design, part)] of the design files of a plan, or an empty list when one of them cannot be read: the lint reports that fault."""
    design = plan.get("design")
    files = [design] if _is_text(design) and not re.match(r"\s*none\b", design, re.IGNORECASE) else design if _is_texts(design) else []
    try:
        with _work_folder(root):
            return [(one, part) for one in map(plan_questions.read_design, files) for part in one.parts]
    except (plan_questions.DesignError, OSError, UnicodeDecodeError):
        return []


def parts_named(change, parts, root):
    """The entries of `design_parts` that a change names, by the heading alone or behind the path of the file."""
    name = change["design"].strip()
    file, _mark, heading = name.partition("#")
    return [(one, part) for one, part in parts if part.name == _heading_words(name) or (
        file.strip() and part.name == _heading_words(heading) and _is_design(root, one, file.strip()))]


LABEL_RE = re.compile(r"\s*[`*]*(accepted|rejected)[`*]*\s*:\s*(?=\S)", re.IGNORECASE)
# A code stands behind a blank or a sign, because `rc1` and `exit1` are names. The `rc` behind a number belongs to a version, as in `2.0 rc 1`.
EXIT_RE = re.compile(r"\b(?:(?:System|sys\.)?exit(?:s|ed)?(?: with)?(?:[ -](?:code|status))?|return[ -]?code|(?<![0-9.-])(?<![0-9.-]\s)rc|errorlevel)(?: is| of)?"
                     r"(?:\s*[:=(]{1,2}\s*|\s+)(-?[0-9]+)", re.IGNORECASE)
# Two codes for one result, such as `exit 0 or 1`.
EITHER_RE = re.compile(r"\b0\s*(?:or|/|\|)\s*-?[1-9]|\b[1-9][0-9]*\s*(?:or|/|\|)\s*0\b", re.IGNORECASE)
STATUS_RE = re.compile(r"\bstatus(?: code)?(?: is| of)?(?:\s*[:=]{1,2}\s*|\s+)([1-5][0-9]{2})\b", re.IGNORECASE)
_FAILS = r"\b(?:(?:refus|reject|fail|abort|crash|den(?:y|ie))\w*|(?:error|exception|traceback)s?\b|invalid\b|non-?zero\b|\w+(?:Error|Exception)\b)"
_NONE = r"(?:(?<![\w.,-])(?:no|not|never|neither|nothing|cannot|without(?: an?)?|0|zero)|\w+n['\u2019]t)"
_SHOWS = r"(?:(?:rais|throw|return|report|print|show|giv|produc|log)\w*|ends? (?:with|in))"
_ZERO = r"(?:(?:0|zero|none|null|false|empty)\b|\[\])"
FAILS_RE = re.compile(_FAILS, re.IGNORECASE)
# A failure that a result denies: `no error`, `raises no error`, `does not raise an error`, `never raises`, `errors: 0` and `error-free`.
DENIED_RE = re.compile(
    rf"(?:\b{_SHOWS}\s+)?{_NONE}(?:\s+{_SHOWS}(?:\s+(?:an?|any))?)?\s+{_FAILS}(?:\s+n?or\s+{_FAILS})*|{_NONE}\s+(?:rais|throw)\w*|\b(?:rais|throw)\w*\s+nothing\b|"
    rf"{_FAILS}[\"'`]?(?:\s+(?:count|number|total|list|rate|field|column))?\s*(?:[:=]|\b(?:is|are|was|were|stays?|remains?|equals?|reads?)(?:\s+at)?\b)\s*{_ZERO}"
    rf"(?=\s*(?:[,;)}}]|\.(?!\d)|and\b|$))|\b(?:error|failure)-free\b|\bempty\s+errors?(?:\s+(?:list|field))?\b", re.IGNORECASE)
# A failure that a result may deny, as in `no such row fails`, `rejects no row` and `invalid rows: 0`.
PERHAPS_DENIED_RE = re.compile(rf"{_NONE}(?:\s+\w+){{1,2}}\s+{_FAILS}|\b0 of \d+(?:\s+\w+)?\s+{_FAILS}|{_FAILS}\s+(?:no|nothing|none)\b|{_FAILS}(?:\s+\w+){{0,2}}\s*[:=]\s*{_ZERO}", re.IGNORECASE)
GOES_ON_RE = re.compile(r"(?<!\bnot )(?<!n['\u2019]t )(?<!\bcannot )\b(?:kept|counted|accepted|passes|succeeds|goes on|gone|fixed|ignored|handled|caught|cleared)\b", re.IGNORECASE)
# Words that can mean a failure and can mean none.
UNCLEAR_RE = re.compile(
    r"\b(?:unauthori[sz]|unknown|missing|panic|seg(?:mentation )?fault|terminat|stop|kill|quit|interrupt|cancel|declin|disallow|unsupported|unexpected|unavailable|unreachable|unresolved|"
    r"unaccept|undefined|corrupt|brok|break|wrong|bad\b|conflict|mismatch|overflow|violat|complain|nothing\b|signal|code\b|status:?\s*\d|SIG[A-Z]{2,}|SystemExit)\w*|(?<!\bno )(?<!\bnor )\bwarn\w*|"
    r"\b[45]xx\b|(?:^\s*|\b(?:returns?|gives?|answers?|responds?|with|an?|HTTP(?:/[\d.]+)?)\s+)[45]\d\d\b(?!\s+\w+s\b)|"
    r"\b(?:rais|throw|block|forbid|prohibit|halt|hang|skip)\w*|\breturns?\s+(?:false|none|null|-1)\b|\b(?:lost|dropped|ignored|illegal|unable|unsuccessful|time(?:s|d)? ?out)\b|\b(?:ok|success|valid|passed)[\"'`]?\s*[:=]\s*(?:false|no|0)\b|\bHTTP\s+[45]\d\d\b|"
    r"(?:\b(?:not|never|cannot)|n['\u2019]t)\s+(?:be\s+)?(?:accept|allow|valid|permit|support|found|possible|pass|succe|work|start|run|ok\b|open|load|pars|read|writ)\w*", re.IGNORECASE)


# Words that say that something comes out: a number, or a verb of a result.
CLEAR_RE = re.compile(
    r"\d|\b(?:one|two|three|four|five|six|seven|eight|nine|ten|all|each|every|both|same|unchanged|ok|true|valid|kept|made|sent|found|held|written|wrote|read|done|"
    r"(?:print|return|show|giv|writ|keep|list|creat|add|count|pass|succeed|exist|appear|see|shown|work|accept|allow|load|sav|stor|updat|send|open|render|convert|pars|match|find|contain|hold|equal|sort|report|"
    r"start|run|end|finish|complet|stay|remain|cop(?:y|i)|mov|mak|produc|generat|replac|merg|print|answer|respond|end|becom|go|get|us|tak|name|set|call|build)(?:e|s|es|ed|d|ing|eed|eeds|eeded|ied|ies)?)\b",
    re.IGNORECASE)


def case_key(given):
    """The words of an input in one form. The marks and the label in front of an accepted or a rejected one do not count."""
    return _flat(re.sub(r"[`*\"]", "", LABEL_RE.sub("", given, count=1))).rstrip(".").lower()


def result_kind(result):
    """`works` or `fails` for the words of a result. None: they say both or neither clearly, so the author types the kind.

    An exit code other than 0 fails, and so does a status code from 400 on. A result without a word of `CLEAR_RE` says nothing clearly.
    """
    exits, said = {int(code) != 0 for code in EXIT_RE.findall(result)}, STATUS_RE.sub(" ", EXIT_RE.sub(" ", DENIED_RE.sub(" ", result)))
    states = {int(code) >= 400 for code in STATUS_RE.findall(EXIT_RE.sub(" ", result))}
    codes = exits | states
    if re.search(r"(?:\b(?:not|never)|n['\u2019]t)\s+exit", result, re.IGNORECASE) or len(codes) > 1 or (codes and EITHER_RE.search(result)):
        return None
    if True in states and not exits and (GOES_ON_RE.search(said) or re.search(rf"{_NONE}\s+(?:\w+\s+)?status\b", result, re.IGNORECASE)):
        return None
    if True in codes:
        return "fails"
    if FAILS_RE.search(PERHAPS_DENIED_RE.sub(" ", said)):
        return None if codes or GOES_ON_RE.search(said) else "fails"
    if FAILS_RE.search(said) or UNCLEAR_RE.search(said):
        return None
    return "works" if codes or CLEAR_RE.search(result) or DENIED_RE.search(result) else None


def design_cases(part):
    """The cases of a design part as entries of `cases` without a test, and without a kind when nobody can tell it. An input that cannot happen gives none."""
    cases = {}
    for row in read_table(part.answers.get("cases", ""), ("Input", "From", "Result"))[0]:
        given, result, label = LABEL_RE.sub("", row["Input"], count=1).strip(), row["Result"].strip(), LABEL_RE.match(row["Input"])
        if blank(given) or blank(result) or re.match(r"cannot happen\b", result, re.IGNORECASE):
            continue
        kind = {"accepted": "works", "rejected": "fails"}[label[1].lower()] if label else result_kind(result)
        cases.setdefault(case_key(given), {"given": given, **({"kind": kind} if kind else {}), "result": result})
    return list(cases.values())


# ---- the cases of a change

SWITCHES = [("on", "off"), ("true", "false"), ("yes", "no"), ("enabled", "disabled"), ("enable", "disable")]
MISSING = r"\b(?:missing|absent|without|omitted|unset|undefined|lacks?|lacking|left out|not (?:set|given|there)|no (?:such )?(?:key|value|setting|entry|option))\b"
OPPOSITE_RE = re.compile(r"\b(?:users?|person|people|operators?|admins?|owners?)\b.*\b(?:set|sets|chose|chosen|chooses|turned|turns|switched|switches|picked|"
                         r"opted|disabled|enabled|changed|typed|wrote|kept|keeps)\b|\bopposite\b|\b(?:turned|switched|set to) off\b|\bopted out\b",
                         re.IGNORECASE | re.DOTALL)
WITHOUT_RULE_RE = re.compile(r"\bcopy\b.*\bwithout\b|\bwithout (?:the|its|this|that) (?:new )?(?:rule|check)\b|"
                             r"\b(?:rule|check)\b.*\b(?:removed|taken out|deleted|disabled|switched off)\b", re.IGNORECASE | re.DOTALL)


_TYPE = r"(?:int|integer|number|float|str|string|bool|boolean)s?"
TYPED_RE = re.compile(rf"(?:an?|any)\s+(?:\w+\s+){{0,2}}(?:{_TYPE}|text|switch|flag|list|path|file|folder|date|word|name|duration|percentage|url|object)", re.IGNORECASE)
DEFAULT_RE = re.compile(r"(?:(?:with|where)\s+)?(?:(?:the|an?|its)\s+)?defaults?(?:\s+value)?(?:\s*[:=]\s*|\s+(?:(?:is|to|of)\s+)?)(\S.*)", re.IGNORECASE)


def _setting(text):
    """(the name of a setting, its values) in a text such as `mode: off, warn or strict`. A type is no value. A text that lists no value gives none."""
    line = re.sub(r"[`\"'{}]", "", text).strip()
    line = re.sub(r"^the (?:new )?(?:setting|key|option)\s+", "", line, flags=re.IGNORECASE)
    form = re.match(r"([\w.\[\]-]+(?: [\w-]+){0,2}?)\s*(?::|=|\(|\b(?:is|takes)\b(?: one of\b)?)\s*(.+)", line, re.DOTALL | re.IGNORECASE)
    if not form:
        return (line if re.fullmatch(r"[\w.-]+", line) else None), []
    body = re.sub(r"\([^()]*\)", " ", form[2]).split(";")[0].strip().rstrip(").,")
    pairs = "|".join(rf"{a}\s*/\s*{b}|{b}\s*/\s*{a}" for a, b in SWITCHES)
    body = re.sub(rf"(?<![\w./-])(?:{pairs})(?![\w/-]|\.\w)", lambda pair: pair[0].replace("/", ", "), body, flags=re.IGNORECASE)
    found, defaults = [], set()
    for word in re.split(r"\s*\|\s*|\s+/\s+|\s*(?<!\d),\s*|\s*,(?!\d)\s*|\s+(?:or|and)\s+", re.sub(r",\s*(?:or|and)\s+", ", ", body)):
        value = re.sub(r"^(?:either|one of)\s+|\s+(?:by|as the|is the) default$", "", word.strip(), flags=re.IGNORECASE)
        if TYPED_RE.fullmatch(value):
            continue
        if form_of_default := DEFAULT_RE.fullmatch(value):
            value = form_of_default[1]
            if len(value.split()) > 2:
                continue
            defaults.add(len(found))
        if not value or len(value.split()) > 2 or value.startswith("["):
            break
        found.append(value)
    plain = [value for k, value in enumerate(found) if k not in defaults]
    types = [value for value in plain if re.fullmatch(_TYPE, value, re.IGNORECASE)]
    if len(types) == 1 and all(value in types or re.fullmatch(r"-?\d[\d.,]*", value) or any(value.lower() in pair for pair in SWITCHES) for value in plain):
        plain.remove(types[0])  # the only name of a type, beside numbers or a switch, is no value
    # A default repeats a value of the list, or it is one more. Alone it says nothing about the other values.
    found = list(dict.fromkeys(value for k, value in enumerate(found) if value in plain or (k in defaults and plain and value.lower() not in map(str.lower, plain))))
    return form[1], found if len(found) > 1 or (found and len(found[0].split()) == 1) else []


def _word(text):
    return rf"(?<![\w.-]){re.escape(text)}(?![\w-]|\.\w)"


def _without_case(forms, cases):
    """The names among {name: pattern} for which no case is left when each case stands for one name only."""
    taken = {}

    def place(name, seen):
        for k, given in enumerate(cases):
            if k not in seen and re.search(forms[name], given, re.IGNORECASE):
                seen.add(k)
                if k not in taken or place(taken[k], seen):
                    taken[k] = name
                    return True
        return False

    return [name for name in forms if not place(name, set())]


def _setting_faults(change, givens, up):
    """What the cases of a changed setting lack."""
    name, values = _setting(_plain_text(change["new"], up)) if _is_text(change.get("new")) else (None, [])
    before = _setting(_plain_text(change["old"], up))[1] if _is_text(change.get("old")) else []
    if len(values) == 1:
        both = next((pair for pair in SWITCHES if values[0].lower() in pair), ())
        values += [v for v in both or before[:1] if v.lower() != values[0].lower()]
    forms = {f"the value {value}": _word(value) for value in dict.fromkeys(values)}
    lacking = _without_case({**forms, "the missing key": MISSING + (rf"|\bno {_word(name)}" if name else "")}, givens)
    return lacking + (["a user who chose the opposite value"] if len(values) < 2 and not any(map(OPPOSITE_RE.search, givens)) else [])


def _systems(design, part):
    answer = part.answers.get("runs-where") or design.answers.get("runs-where") or ""
    text = re.sub(r"\([^()]*\)|[`*]", " ", labelled(answer, ("folder", "systems", "encoding", "tools", "offered", "shown by", "differs")).get("systems", ""))
    names = [re.sub(r"^(?:both|on)\s+", "", name.strip().rstrip("."), flags=re.IGNORECASE) for name in re.split(r"[,;/&+]|\s(?:and|or)\s", text)]
    return [name for name in dict.fromkeys(names) if re.match(r"[A-Za-z]", name) and not blank(name)]


def _test_files(test, up):
    """The files that a test names, or None when a criterion or a check such as C2.1 runs the case."""
    text = _plain_text(test, up).strip()
    if re.fullmatch(r"C\d+(?:\.\d+)?", text):
        return None
    return [re.sub(r":\d.*$|[.:]+$", "", word) for word in _words_of(text.split("::")[0]) if _is_path_word(word)]


def _test_fault(test, task, up, files):
    """Why a test names no file that exists or that a task writes, or None. `files` keeps the list of the files on the disk."""
    site, names = up["site"], _test_files(test, up)
    if names is None:
        return None
    if not names:
        return "which names no test file. Type its path and the name of the test, such as `tests/test_rows.py::test_short`"
    for name in names:
        key = _file_key(name, up)
        written = [path for other in _plan_tasks(up["plan"]) for path, _new in _own_files(
            {"outputs": [out for out in _rows(other, "outputs") if out.get("action") != "delete"]})]
        if "{" in name or any(_same_file(name, path, up) or (path.endswith("/") and _below(key, _file_key(path, up)) is not None) for path in written):
            return None
        if _state(up["before"], key, True)[0] in ("there", "open"):
            return None
        if site.root and not files:
            from plan_fields import _files
            files.extend(_files(up["config"], site.root))
        if any(f"/{path}".endswith(f"/{name}") for path in files):
            return None
    return f"and {names[0]} neither exists nor stands in the outputs. Add the test file to `outputs`, or name the right file"


def _cases(task, where, errors, up):
    changes, root, files = _located(task, "changes", where), up["site"].root, []
    parts = design_parts(up["plan"], root) if root and any(_is_text(change.get("design")) for _at, change in changes) else []
    readable = bool(parts)
    settings = any(effect.get("kind") == "settings" for effect in _rows(task, "effects"))
    for at, change in changes:
        cases = [(spot, case) for spot, case in _located(change, "cases", at) if _is_text(case.get("given"))]
        givens = [_plain_text(case["given"], up) for _spot, case in cases]
        if cases:
            kinds = [case.get("kind") for _spot, case in cases]
            errors.extend(f"{at}: 'cases' holds no case of the kind {kind}. Add one"
                          + ("" if kind == "works" else " whose test shows the defect" if change.get("kind") == "repair" else
                             ", or `given: none` with the reason in 'result' when no input can fail")
                          for kind in ("works", "fails") if kind not in kinds)
            for spot, case in cases:
                if change.get("kind") != "design" and _is_text(case.get("test")) and case["given"].strip().lower() != "none" and (
                        fault := _test_fault(case["test"], task, up, files)):
                    errors.append(f"{spot}: 'test' is {_quoted(case['test'])}, {fault}")
            if change.get("kind") == "change setting":
                errors.extend(f"{at}: 'cases' of a setting holds no case for {what}. Add one whose 'given' names it, such as {_quoted(sample)}"
                              for what in _setting_faults(change, givens, up)
                              for sample in ["a config without the key" if what == "the missing key" else
                                             f"a config with {what}" if what.startswith("the value") else "the user set it to off"])
            elif settings and any(_is_code(out) for out in _home_outputs(change, task, up)) and not any(map(OPPOSITE_RE.search, givens)):
                errors.append(f"{at}: 'cases' holds no case in which the user chose the opposite value, and the task changes a settings file. "
                              "Add one, such as \"the user set the switch to off\"")
        if not readable or not _is_text(change.get("design")):
            continue
        named = parts_named(change, parts, root)
        if len(named) != 1:
            told = f"which {len(named)} design parts bear. Put the path of the file in front, as in `docs/design.md#rows`" if named else "which is no design part"
            errors.append(f"{at}: 'design' names {_quoted(change['design'])}, {told}")
            continue
        _lint_part(at, change, *named[0], cases, givens, errors)
        if part_answer := named[0][1].answers.get("outside-target"):
            _lint_outside(at, change, part_answer, named[0][1], errors, up)
        if up.get("design_parts"):
            _lint_untaken(at, change, named[0][1], parts, errors, up)


def _lint_part(at, change, design, part, cases, givens, errors):
    """The cases that the design part of a change demands beside its own ones."""
    systems = _systems(design, part)
    if cases and len(systems) > 1:
        # A given may name the system by its first word, as `Windows` for `Windows 11`.
        firsts = [name.split()[0].lower() for name in systems]
        forms = {name: _word(name) if firsts.count(name.split()[0].lower()) > 1 else _word(name.split()[0]) for name in systems}
        errors.extend(f"{at}: 'cases' holds no case for {name}, and the design names the systems {', '.join(systems)}. Add one whose 'given' names it, "
                      f"such as {_quoted(f'a file on {name}')}" for name in _without_case(forms, givens))
    if "check" in part.kinds and change.get("kind") != "design" and not any(
            case.get("kind") == "fails" and WITHOUT_RULE_RE.search(given) for (_spot, case), given in zip(cases, givens, strict=True)):
        errors.append(f"{at}: the design part `{part.name}` is a check, and no case shows that its test needs the rule. Add a case of the kind fails, "
                      "with the 'given' \"a copy of the code without the rule\" and its test")


OUTSIDE_LABELS = ("test", "refuses", "returns", "folder", "root")
_NAME = r"[`\"']([^`\"'\s]+)[`\"']"
FOLDER_RE = re.compile(rf"\b(?:folder|directory|root)\s+{_NAME}|{_NAME}\s+(?:folder|directory)\b", re.IGNORECASE)


def _target_folder(answer, part):
    """The folder in which a design part may write, from its answer on outside targets or on what it touches, or None."""
    fields = labelled(answer, OUTSIDE_LABELS)
    said = [fields.get("folder", ""), fields.get("root", "")]
    for text in said:
        if words := _words_of(text):
            return words[-1] if len(words) < 3 else next((word for word in words if "/" in word), words[-1])
    for text in (answer, labelled(part.answers.get("off-switch", ""), ("touches",)).get("touches", "")):
        named = [one or other for one, other in FOLDER_RE.findall(text)] + [word for word in _words_of(text) if word.endswith("/")]
        if named:
            return named[0]
    return None


# A path that starts outside every folder of the code: above the project, at a root, at a drive or at a home folder.
OUTSIDE_RE = re.compile(r"\.\.(?:[/\\]|$)|~(?:[/\\]|$)|[/\\]+[\w.]|[A-Za-z]:[/\\]|\$\{?\w+\}?[/\\]")
# One slash in front can also open a route or a slash command. The folder of a system behind it says that it is a path.
ROUTE_RE = re.compile(r"[/\\](?![/\\]|(?:tmp|etc|home|usr|var|opt|mnt|Users|root|srv|dev)(?:[/\\]|$))")


def _target(given):
    """The path that an input names at any place, such as `../orders`, "the target data/a.csv" or `--out data --force`, or None.

    A path that lies outside at first sight counts in a text of any length. Another one, and what `ROUTE_RE` matches, counts in a short
    text, or beside the word `outside`, because a long sentence may only speak of a file, a route or a slash command.
    """
    words = [word if re.search(r"(?:^|[/\\])\.{1,2}$", word) else word.rstrip(".:") for word in _words_of(given)]
    short = len(words) <= 5 or "outside" in words
    outside = [word for word in words if OUTSIDE_RE.match(word) and (short or not ROUTE_RE.match(word))]
    if outside:
        return outside[-1]
    if not words or not short:
        return None
    paths = [word for word in words if _is_path_word(word) and re.search(r"\w", word)]
    if not paths and len(words) > 1 and words[0].startswith("-") and all(word.startswith("-") for word in words[2:]) and not words[1].startswith("-"):
        paths = words[1:2]
    return paths[-1] if paths else None


def _lint_outside(at, change, answer, part, errors, up):
    """New code that writes owes a case in which it refuses a path outside its folder."""
    if change.get("kind") == "design" or not any(_is_code(out) for out in _home_outputs(change, up["task"], up)):
        return
    folder, root = _target_folder(answer, part), up["site"].root
    targets = [target for case in _rows(change, "cases") if case.get("kind") == "fails" and _is_text(case.get("given"))
               and (target := _target(_plain_text(case["given"], up)))]

    def resolved(path):
        return Path(os.path.realpath(root / os.path.expanduser(path)))

    inside = [target for target in targets if folder and resolved(target).is_relative_to(resolved(folder))]
    if not targets:
        errors.append(f"{at}: 'cases' holds no case of the kind fails with a target outside {folder or 'the folder of the code'}, and the design part "
                      f"`{part.name}` writes, deletes or starts something. Add one whose 'given' is a real path such as `../orders`, and let its test use a "
                      "stub for the write")
    elif len(inside) == len(targets):
        errors.append(f"{at}: 'given' is {_quoted(inside[0])}, which lies inside {folder}, the folder of the design part `{part.name}`, so the case shows no "
                      "refusal. Name a real path outside it")
    elif not folder and up.get("notes") is not None:
        up["notes"].append(f"{at}: the answer `outside-target` of the design part `{part.name}` names no folder, so nobody compared {_quoted(targets[0])} with it. "
                           "Add a line such as `folder: out/`")


def _lint_untaken(at, change, part, parts, errors, up):
    """A design case that no change takes. `derive` gives a change that names a part alone each case of the part, so only a part
    of several changes is tested, at the first of them."""
    root = up["site"].root
    sharing = [other for task in _plan_tasks(up["plan"]) for other in _rows(task, "changes")
               if _is_text(other.get("design")) and len(found := parts_named(other, parts, root)) == 1 and found[0][1] is part]  # equal parts may stand in two files
    if len(sharing) < 2 or sharing[0] is not change:
        return
    taken = {case_key(case["given"]) for other in sharing for case in _rows(other, "cases") if _is_text(case.get("given"))}
    errors.extend(f"{at}: no change takes the case {_quoted(case['given'])} of the design part `{part.name}`, which {len(sharing)} changes name. "
                  "Repeat its 'given' in the change that carries it out" for case in design_cases(part) if case_key(case["given"]) not in taken)
