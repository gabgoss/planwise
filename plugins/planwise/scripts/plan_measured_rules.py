"""Test where the numbers of a check come from, which outputs run, and the records of a measured run. `scaffold_plan.py` offers these functions again.

* `_lint_source`, `_counts_alike`, `_own_evidence`: the source of an expected number.
* `_lint_measured`, `_is_measured`, `_types_figure`: a figure that a person typed for a measured run.
* `_lint_records`, `_record_faults`, `_acts`: the rule on the records that do not count.
* `_lint_executed`, `_executes`, `_launched`: an output that a program executes and that no check runs.

The docstring of `plan_schema_2.py` states each rule under "Numbers of a check or a run", "Own evidence", "Executed outputs" and "Measured runs".
"""

import sys

sys.dont_write_bytecode = True  # an installed plugin must not grow scripts/__pycache__

import fnmatch
import posixpath
import re
from itertools import pairwise
from pathlib import Path

from plan_command_rules import FRONT_VALUES, _clauses
from plan_names import _spec_strings
from plan_spec_base import (
    ITEM_KINDS,
    TASK_ID_RE,
    _citations,
    _cited,
    _cites_zero,
    _claimed_command,
    _criterion_id,
    _file_key,
    _has,
    _home_outputs,
    _is_text,
    _is_texts,
    _located,
    _numbered_id,
    _once,
    _quoted,
    _repeated,
    _rows,
    _same_file,
    _split_paths,
    _typed_count,
    _words_of,
    path_kind,
)
from scaffold_render import is_int
from shell_scan import (
    _SEARCHES,
    ASSIGN_RE,
    FILTERS,
    SHELL_VALUES,
    SHELLS,
    _is_powershell,
    _is_stream,
    _scan,
    _search_words,
)

# The one form in which an output of the task itself is a source: its state at a commit.
AT_COMMIT_RE = re.compile(r"[^\s{]\S*\s+\S.*\s+at\s+(?:base|[0-9a-f]{7,40}|\{fact:[^{}]+\})", re.DOTALL)
CAP_RE = re.compile(r"\bcap\b(?: of \S+)?")
# Commands that print or compare what was typed, and the words that only order them.
SHELL_WORDS = {"test", "[", "[[", "echo", "printf", "true", "false", ":", "exit", "set", "export", "local", "read", "let", "expr", "cd",
               "if", "then", "else", "elif", "fi", "for", "while", "until", "do", "done", "case", "esac", "]", "]]",
               "Write-Output", "Write-Host"}
# A number that a sentence gives as exact. A word in front of it can make it a limit or a name.
_COUNT = r"(?:\d+|two|three|four|five|six|seven|eight|nine|ten|eleven|twelve)"
EXACT_RE = re.compile(rf"(?<![\w./#-]){_COUNT}(?![\w/-]|\.\d)", re.IGNORECASE)
NO_COUNT_RE = re.compile(r"\b(?:least|most|than|up to|under|over|below|above|within|about|around|roughly|approximately|nearly|almost|as many as|as few as|"
                         r"(?:max|min)(?:imum|\.)?(?: number)?(?: of)?|(?:limit|cap) of|exceeds?|exit|code|status|step|version|line|part|phase|check|"
                         r"rule|item|case|gate|level|sprint|session|task|python|section|chapter|page|row|column|table|figure|appendix)\s+$|(?:[<>~\u2264\u2265]|[<>]=)\s*$", re.IGNORECASE)
# A range, a list of names such as "steps 3 and 4", and a number with the words of a limit behind it.
LIMIT_RE = re.compile(rf"(?<![\w./#-]){_COUNT}\s*\u2013\s*{_COUNT}(?![\w/-]|\.\d)|"
                      rf"\b(?:step|line|part|phase|check|rule|item|case|gate|level|sprint|session|task|section|chapter|page|row|column|table|figure)s\s+"
                      rf"{_COUNT}(?:\s*(?:,\s*and|,|and|\u2013)\s*{_COUNT})+\b|"
                      rf"\b(?:between\s+{_COUNT}(?:\s+\w+)?\s+and|from\s+{_COUNT}(?:\s+\w+)?\s+(?:up\s+)?to|{_COUNT}\s+(?:to|or))\s+{_COUNT}\b|"
                      rf"\b{_COUNT}(?:\+(?!\s*\d)|(?:\s+\w+){{0,2}}?\s+(?:or\s+(?:more|fewer|less|above|below|over|under|smaller|larger|bigger|greater|higher|lower|shorter|longer)\b|at\s+(?:the\s+)?(?:most|least)\b(?!\s+\w)))",
                      re.IGNORECASE)
# A list that the plan itself made: a word for a part of the plan, or a field of the spec.
PLAN_LIST_RE = re.compile(rf"(?:the|a|an|all|any|each|every|this|these|its|our|my|same)\s.*|(?:plan|sprint|session|task)s?(?:\[\d*\])?\.\w.*|"
                          rf"(?:outputs|changes|edits|steps|tasks|items|facts|criteria|reads|sessions|sprints)\b(?![./-]).*|{TASK_ID_RE.pattern}.*",
                          re.IGNORECASE | re.DOTALL)


def _is_path_word(word):
    return "/" in word or bool(re.search(r"\.[A-Za-z]\w*$", word)) or "*" in word


def _own_files(task):
    """(path, new) of each file that a task writes, the names of a split included. A new one does not exist before the work."""
    files = []
    for out in _rows(task, "outputs"):
        if _is_text(out.get("path")):
            files.append((out["path"], out.get("action") in ("create", "move")))
            files += [(name, True) for name in _split_paths(out) if name != posixpath.normpath(out["path"].replace("\\", "/"))]
    return files


def _names_file(text, path, up, above=False):
    """A word of the text names this file, or a file in this folder. With `above`, a folder or a glob that covers it counts too."""
    own = posixpath.normpath(path.replace("\\", "/"))
    for word in _words_of(text):
        name = posixpath.normpath(word.replace("\\", "/"))
        if name in (".", "/"):
            if above and name == ".":
                return True
            continue
        covers = f"/{name}/" in f"/{own}" or ("*" in name and fnmatch.fnmatch(own, name))  # something of `own` stands below the folder
        if _same_file(name, own, up) or f"/{own}/" in f"/{name}/" or (above and covers):
            return True
    return False


def _own_evidence(text, task, up):
    """Why a source is the work of the task itself, or None."""
    text = text.strip()
    if AT_COMMIT_RE.fullmatch(text) or CAP_RE.match(text):
        return None
    own = re.escape(_numbered_id(up, task))
    for name in re.findall(r"\{(fact:[^{}]+)\}", text):
        fact = _cited(name, up, task) or {}
        if _is_text(fact.get("made_by")) and re.match(rf"{own}(?!\d)", fact["made_by"].strip()):
            return f"a step of this task makes {{{name}}}"
    for out in _rows(task, "outputs"):
        if any(_is_text(part.get("name")) and part["name"].strip() == text for part in _rows(out, "holds")):
            return f"{text} is a part of an output of this task"
    for path, _new in _own_files(task):
        key = _file_key(path, up)
        for word in _words_of(text):
            if f"{_file_key(word, up)}/".startswith(f"{key}/"):
                return f"{path} is an output of this task"
            if _same_file(word, path, up):
                return f"{path} is an output of this task"
    return None


def _counted_by(command, powershell=False):
    """What a command counts: for each program its name with its wrappers, its options and its other words, without a bare number."""
    counted = []

    def spelled(path):
        return posixpath.normpath(path.replace("\\", "/") if powershell else path)

    for part in _scan(command, powershell).parts:
        program, *words = part.bare or [w for w in part.words if not ASSIGN_RE.match(w)] or [""]
        read = [target.outer for sign, target in part.redirects if "<" in sign and not _is_stream(sign, target)]
        if program in ("true", ":") or not (program or read):
            continue
        front, kind = [w.outer for w in part.front if not re.fullmatch(r"\d+", w)], "rg" if program == "rg" else "grep"
        if program == "git" and words[:1] == ["grep"]:
            front, kind, words = [*front, "git"], "git", words[1:]
            program = "grep"
        if program in _SEARCHES:
            flags, others = _search_words(words, kind)
        else:
            flags = [w.outer for w in words if w.startswith("-")]
            others = [w.outer for w in words if not w.startswith("-") and not re.fullmatch(r"\d+", w)]
        counted.append((" ".join([*front, program]), sorted(flags), sorted(map(spelled, others + read))))
    return counted


def _counts_alike(command, other, folder, powershell=False):
    """Two commands have the same programs, flags and paths. `folder` is where the first one runs, when it is not the project
    root. The shell of the first one reads both, because a fact names no shell."""
    one, two = _counted_by(command, powershell), _counted_by(other, powershell)
    if folder and len(one) == len(two):
        one = [(program, flags, sorted(w if w in theirs else posixpath.normpath(posixpath.join(folder, w)) for w in words))
               for (program, flags, words), (_p, _f, theirs) in zip(one, two, strict=True)]
    return one == two


def _judges_nothing(command, powershell=False):
    """The command holds only shell words and literals: no path, and no program that reads the repository."""
    parts = _scan(command, powershell).parts
    for part in parts:
        bare = part.bare
        if bare and bare[0] not in SHELL_WORDS and not bare[0].startswith("(("):
            return False
        if any(sign.endswith("<") and "<<" not in sign for sign, _target in part.redirects):
            return False
        texts = [word.outer for word in part.words] + [target.outer for _sign, target in part.redirects]
        if any(_is_path_word(piece) for text in texts for piece in _words_of(text)):
            return False
        # An operand of a file test, such as `test -e Makefile`, is a path without a mark of its own.
        if bare[:1] in (["test"], ["["], ["[["]) and any(
                re.fullmatch(r"-(?:[a-hkprstuwxGLNOS]|nt|ot|ef)", word) and after not in ("]", "]]") for word, after in pairwise(bare)):
            return False
    return bool(parts)


def _is_measured(check, up):
    """The check judges a live, paid, single or repeated run, whose figures nobody can fix before the run."""
    return _has(check, "record_rule") or _once(check, up) or _repeated(check, up)


def _names_wish(source, plan, kinds=ITEM_KINDS):
    """A source names an item of the plan of one of these kinds. A version 1 plan holds no items, so there the form of an id counts."""
    text = re.sub(r"\{[^{}]*\}", " ", source)
    if plan.get("spec_version") != 2:
        return bool(re.fullmatch(r"[A-Za-z]+-?\d+(?:[:,;]\s.*)?", text.strip(), re.DOTALL))
    return any(item.get("kind") in kinds and _is_text(item.get("id"))
               and re.search(rf"(?<![\w./#-]){re.escape(item['id'].strip())}(?![\w/-]|\.\w)", text) for item in _rows(plan, "items"))


def _types_figure(check, up):
    """`expect` holds a number other than 0 that a person typed, in the entry itself or in the fact or the claim that it cites."""
    names = [name for entry in _spec_strings(check.get("expect")) for name in re.findall(r"^\s*[<>]?= \{((?:fact|claim):[^{}]+)\}", entry)]
    rows = [row for name in names if (row := _cited(name, up, up["task"])) and not _cites_zero(name, up, up["task"])]
    return _typed_count(check, up) or any(not _is_text(row.get("command")) for row in rows)


def _counts_text(check, up):
    """The check counts something in a text, such as the headings of a report: its command runs nothing, each number is exact, and
    a file part gives it. A lower or an upper limit is a figure of the run, also when a search reads it from a log."""
    command, source = check.get("command"), check.get("expect_from")
    first = source.split()[0] if _is_text(source) else ""
    return (_is_text(command) and not _executes(command, _is_powershell(check, up["task"])) and _is_path_word(first) and not first.startswith("{")
            and not any(re.match(r"\s*[<>]=", entry) for entry in _spec_strings(check.get("expect"))))


def _lint_measured(check, where, errors, up, criterion):
    """A figure decides over a measured run only when a requirement or an exit criterion of the plan asks for it."""
    if criterion.get("strength") == "report" or not _is_measured(check, {**up, "criterion": criterion}) or not _types_figure(check, up) or _counts_text(check, up):
        return
    source = check.get("expect_from")
    if not (_is_text(source) and _names_wish(source, up["plan"], ("requirement", "exit criterion"))):
        errors.append(f"{where}: 'expect' lets a figure of a measured run decide whether the work passes, and 'expect_from' names no item of the "
                      "kind requirement or exit criterion. Name the item that asks for it, such as `R2`, or give the criterion "
                      f"`strength: report`, so that the value is only printed, got {_quoted(source)}")


# The kinds of record that a rule must mention: the words of an error, the word that the rule must hold, and the forms that name such a record.
_NO_OUTPUT = r"\b(?:no|without(?:\s+(?:any|an?))?)\s+(?:output|results?|answers?|records?|data|content|text|reply)\b"
_ODD = r"(?:wrong|bad|false|invalid|incorrect|unexpected|mismatched|different|another|other(?!\s+than\b))"
RECORD_KINDS = (
    ("missing", r"\bmissing\b", rf"\bmissing\b|{_NO_OUTPUT}"), ("empty", r"\bempty\b", r"\bempty\b"), ("double", r"\bdoubled?\b", r"\bdoubled?\b"),
    ("of a wrong version", r"\bversions?\b", rf"\b{_ODD}\s+versions?\b|^versions?$"),
    ("not exercised", r"\bnot[\s-]+exercised\b", r"\bnot[\s-]+exercised\b"),
)
_SETTINGS = r"(?:settings?|inputs?|switch(?:es)?|flags?|options?|arguments?|parameters?|config(?:uration)?s?)\b"
_SETTING = rf"\b{_SETTINGS}"
# The odd word stands in front of the setting, with one word between them at most, or behind it as in "a run whose flag is wrong".
WRONG_SETTING = rf"\b{_ODD}\s+(?:(?!than\b|and\b|or\b)\w+\s+)?{_SETTINGS}|{_SETTING}\s+(?:(?:is|are|was|were)\s+{_ODD}\b|differs?\b|does\s+not\s+match\b)"
_KIND_FORM = "|".join(form for _name, _word, form in RECORD_KINDS)
BAD_RECORD_RE = re.compile(rf"(?<!\bnot )(?<!\bnon-)(?<!\bno )(?:{_KIND_FORM})", re.IGNORECASE)
WRONG_SETTING_RE = re.compile(rf"(?<!\bnot )(?<!\bno )(?:{WRONG_SETTING})", re.IGNORECASE)

# The words of a clause. A clause goes on with the kind of the one before it when it opens with a pronoun, a word for the record or its
# result, or a verb. A clause that opens with another subject speaks of something else.
_RECORDS = r"(?:records?|runs?|cases?|ones?|outputs?)"
_RESULTS = r"(?:values?|results?|scores?|marks?|rates?|points?|grades?|verdicts?|outcomes?)"
_AUX = (r"(?:is|are|was|were|be|been|being|do|does|did|has|have|must|may|might|can|could|will|would|shall|should|also|always|never|not|cannot|don't|doesn't|"
        r"then|still|simply|just|therefore|thus|to|by|mean|it|they|them)")
_GIVE = (r"(?:count|scor|treat|mark|rat|grad|us|enter|earn|receiv|add|contribut|weigh|becom|equal|set)(?:e|s|es|ed|d|ing)?|gets?|got|getting")
_READ = r"(?:read|record|log|report|tak|regard|consider|class|judg|giv|return|yield)(?:e|s|es|ed|d|en|n|ing)?|classif(?:y|ies|ied)|took|gave"
_FILL = rf"(?:(?:it|them|this|that|these|the|a|an|its|their|such|each|every|all|any|in|of|as|for|with|or|bad|{_RECORDS}|{_RESULTS}|mean|average|total)\s+|(?:{_KIND_FORM}|{WRONG_SETTING})\s+){{0,9}}?"
_UNIT = r"(?:points?|scores?|percent)"
# What may stand behind a value that alone is the action: its unit, and what the value is for.
_THE = r"(?:the|this|that)"
_BEHIND = (rf"(?:\s*%|\s+{_UNIT})?(?:\s+(?:in|for|to|of)\s+(?:it|{_THE}\s+(?:(?:run|record|case|work|task|check|criterion|session|mean|average|total|sum)|{_RESULTS})))*")
_TAIL = (rf"(?=\W*$|\s+(?:{_UNIT}|(?:in|for|to)\s+(?:it|{_THE})|of\s+(?:it|{_THE}\s+(?:run|record|case|work|task|check))|by|on|or|today)\b|\s*%)")
_ZERO, _FAIL = rf"(?:0(?:\.0+)?(?!\.?\d)|zero){_TAIL}", rf"(?:fail(?:s|ed|ures?)?)(?:\s+(?:runs?|records?|checks?))?{_TAIL}"
_IS = r"(?:is|are|was|were|means?|equals?|becomes?)\s+(?:then\s+|always\s+|also\s+)?(?:an?\s+|the\s+)?"
_WORK = r"(?:the|this|that|its)\s+(?:run|work|check|task|test|criterion|session)|it|them"
CONDITION_RE = re.compile(r"\b(when(?:ever)?|if|unless|until|once|because|since|where|as soon as|as long as)\b.*", re.IGNORECASE | re.DOTALL)
PRONOUN_RE = re.compile(r"(?:it|they|this|these|those|them|such)\b", re.IGNORECASE)
GOES_ON_RE = re.compile(rf"(?:or\s+)?(?:{PRONOUN_RE.pattern}|(?:(?:the|its|their|each|every|that)\s+)?(?:{_RECORDS}|{_RESULTS})\b(?!\s+(?:that|which|whose|with|without)\b)|"
                        rf"which\b|{_AUX}\b|(?:{_GIVE}|{_READ}|makes?|making|lets?|fails?|failed)\b)", re.IGNORECASE)
NEW_SUBJECT_RE = re.compile(rf"(?:only\s+)?(?:an?|the|any|each|every|all|other|another|our|no|nothing|{_RECORDS}|answers?|{_ODD}|right|failed)\b", re.IGNORECASE)
# A verb that somebody denies: "never counts", "must not be read", "do not drop or count", "instead of counting".
_DENIAL = r"(?:\b(?:not(?![\s-]+exercised)|never|cannot|neither|nor|without|instead\s+of|rather\s+than)\b|n't\b)"
DENIED_RE = re.compile(rf"{_DENIAL}(?:(?:\s+\w+){{1,4}}\s+n?or)?(?:\s+{_AUX})*\s*$", re.IGNORECASE)
DENIES_RE = re.compile(rf"(?:none|nothing|nobody|neither)\b|no\s+(?:\w+\s+)*?{_RECORDS}\b", re.IGNORECASE)
# The verb of a clause that only describes the record: "a file that counts 0", "a file whose result is 0".
DESCRIBES_RE = re.compile(r"\S\s+(?:that|which|who|whose(?:\s+(?!is\b|are\b|was\b|were\b)\w+){1,3})\s+$", re.IGNORECASE)
AGAIN_RE = re.compile(r"\b(?:again|rerun|repeat(?:ed)?|drop(?:ped)?|discard(?:ed)?|ignored?|remove[d]?)\b", re.IGNORECASE)


def _gives(value, read, more=""):
    """The pattern of a verb that gives a record this value, in the group "verb", or that says it is this value, in the group "is".

    `read` is the pattern of the words between a verb such as `read` or `give` and the value. Such a verb alone may describe the record."""
    subject = rf"(?:^|\b(?:{PRONOUN_RE.pattern}|{_RECORDS}|{_RESULTS}|{_KIND_FORM}{more})\s+)"
    return re.compile(rf"\b(?P<verb>(?:{_GIVE})\s+{_FILL}(?:as\s+|for\s+|to\s+|of\s+|at\s+)?(?:an?\s+|the\s+)?{value}|"
                      rf"(?:{_READ})\s+{read}(?:an?\s+|the\s+)?{value})|{subject}(?P<is>{_IS}{value})", re.IGNORECASE)


GIVES_0_RE = _gives(_ZERO, rf"(?:{_FILL}(?:as|to|for|of)|it|them|{_RESULTS})\s+")
GIVES_FAIL_RE = _gives(_FAIL, rf"(?:{_FILL}(?:as|to|for)\s+)?", f"|{WRONG_SETTING}")
IS_0_RE = re.compile(rf"(?:as\s+)?(?:(?:the\s+|its\s+|an?\s+)?{_RESULTS}\s+(?:of\s+)?)?(?:an?\s+)?{_ZERO}{_BEHIND}", re.IGNORECASE)
IS_FAIL_RE = re.compile(rf"(?:an?\s+|the\s+)?{_FAIL}{_BEHIND}", re.IGNORECASE)
MAKES_FAIL_RE = re.compile(rf"\b(?P<verb>fail(?:s|ed)?\s+(?:{_WORK})\b|(?:makes?|making|lets?)\s+(?:{_WORK})\s+(?:an?\s+)?{_FAIL})", re.IGNORECASE)
ENDS_FAILED_RE = re.compile(r"(?P<verb>\bfails|\b(?:has|have)\s+failed)\W*$", re.IGNORECASE)


def _acts(clause, forms):
    """A verb of the clause gives this value. A verb behind a denial or in a description of the record gives none."""
    return any(not DENIED_RE.search(clause[:at]) and not DESCRIBES_RE.search(clause[:at])
               for form in forms for hit in form.finditer(clause)
               for at in [hit.start("verb") if hit["verb"] else hit.start("is")])


def _record_faults(rule):
    """The faults of a record rule: "0" when the action of a bad record gives the value 0, "FAIL" when that of a wrong setting is a FAIL.

    The rule is cut into clauses. A clause names the kind of a record, and its verb is the action, as in `empty: run it again` or
    "a missing record is dropped". A clause without a kind goes on with the kind before it. An unknown action is no fault.
    """
    faults, last, kinds, denied, condition = [], None, set(), False, False
    for number, clause, labelled, label, rest in _clauses(rule):
        own = CONDITION_RE.sub("", clause).strip()
        named = "" if re.match(r"unless\b", clause, re.IGNORECASE) else re.sub(r"\bunless\b.*", "", clause, flags=re.IGNORECASE)
        found = {"0"} if BAD_RECORD_RE.search(named) else set()
        found |= {"0", "FAIL"} if WRONG_SETTING_RE.search(named) else set()
        bare = labelled or condition  # behind a label or a condition the value alone is the action
        goes_on = bool(GOES_ON_RE.match(own)) and (number == last or bool(PRONOUN_RE.match(own)))
        goes_on = goes_on or (number == last and bare and bool(IS_0_RE.match(own) or IS_FAIL_RE.match(own)))
        inherits = denied and number == last and bool(re.match(r"n?or\b", own, re.IGNORECASE))
        if found:
            kinds = found
        elif not goes_on and (number != last or label or NEW_SUBJECT_RE.match(own)):
            kinds = set()
        denied = inherits or bool(re.search(_DENIAL, own, re.IGNORECASE))
        condition, last = bool(clause) and not own, number
        if not kinds or not (found or goes_on) or inherits or DENIES_RE.match(own):
            continue
        if "0" in kinds and (_acts(own, [GIVES_0_RE]) or (bare and IS_0_RE.fullmatch(own))):
            faults.append("0")
        if "FAIL" in kinds and (_acts(own, [GIVES_FAIL_RE, MAKES_FAIL_RE]) or (bare and IS_FAIL_RE.fullmatch(own))
                                or (_acts(own, [ENDS_FAILED_RE]) and not AGAIN_RE.search(rest))):
            faults.append("FAIL")
    return faults


def _lint_records(check, where, errors):
    """The rule on the records of a measured run: each record that does not count, and the run with a wrong setting."""
    if is_int(check.get("repeats")) and check["repeats"] < 1:
        errors.append(f"{where}: 'repeats' must be 1 or more, the number of runs that the result needs, got {check['repeats']}")
    if not _is_text(check.get("record_rule")):
        return
    rule = check["record_rule"]
    lacking = [name for name, word, _form in RECORD_KINDS if not re.search(word, rule, re.IGNORECASE)]
    if lacking:
        errors.append(f"{where}: 'record_rule' does not say what happens to a record that is {', '.join(lacking)}. Name each case in these words, "
                      f"such as `empty: run it again`, got {_quoted(rule)}")
    if not re.search(_SETTING, rule, re.IGNORECASE):
        errors.append(f"{where}: 'record_rule' does not say what happens to a record with a wrong setting or input, and how the reader tells it from "
                      f"a failed run, such as `wrong setting: drop it, the header shows it`, got {_quoted(rule)}")
    faults = _record_faults(rule)
    form = "Write each case as `<case>: <action>`, such as"
    if "0" in faults:
        errors.append(f"{where}: 'record_rule' lets a record that does not count read as 0, which changes the result. {form} "
                      f"`empty: run it again`, got {_quoted(rule)}")
    if "FAIL" in faults:
        errors.append(f"{where}: 'record_rule' counts a run with a wrong setting as a FAIL, and such a run tested nothing. {form} "
                      f"`wrong setting: drop it`, got {_quoted(rule)}")


def _lint_source(row, where, errors, up, task, criterion=None):
    """The source of the number in `expect` of a check, or of a run when `criterion` is None. `_keys` tested that it is given."""
    known = _citations(up["plan"], task)
    numbers = [name for entry in _spec_strings(row.get("expect")) for name in re.findall(r"^\s*(?:[<>]?=|same as) \{((?:fact|claim):[^{}]+)\}", entry)]
    source, computed, single = row.get("expect_from"), False, None
    measured = criterion is not None and _is_measured(row, {**up, "criterion": criterion})
    if _is_text(source):
        own = _own_evidence(source, task, up)
        head = re.split(r"[:,;]\s", source.strip(), maxsplit=1)[0]  # the words behind it explain the source
        flat = re.sub(r"\{(?:fact|claim):[^{}]+\}", "@", head)
        if any(_has(out, "cap") for out in _rows(task, "outputs")):
            flat = CAP_RE.sub("@", flat)
        if criterion is not None and (_has(criterion, "items") or _has(criterion, "items_from")):
            flat = re.sub(r"\bitems\b", "@", flat)
        first = source.split()[0]
        formed = "@" in flat and re.fullmatch(r"[@\d.\s()+\-*/x]+", flat)
        if own:
            errors.append(f"{where}: 'expect_from' names the work of the task itself, because {own}. Name a source outside the task, or "
                          f"`<path> <part> at <commit>`, such as `docs/guide.md ## Rows at base`, got {_quoted(source)}")
        elif not formed and not (measured and _names_wish(source, up["plan"])) and not (_is_path_word(first) and not first.startswith("{") or first.startswith("{plugin_root}/")):
            errors.append(f"{where}: 'expect_from' must be {'' if criterion is None else '`items`, '}a fact, a claim, a file part, or arithmetic "
                          f"on them, such as `{{fact:rows_before}} + 2`, got {_quoted(source)}")
        computed = bool(formed and re.search(r"[-+*/x]", flat))
        single = re.fullmatch(r"\{((?:fact|claim):[^{}]+)\}", head)
        numbers += re.findall(r"\{((?:fact|claim):[^{}]+)\}", source)
    for name in dict.fromkeys(numbers):
        if name not in known:
            errors.append(f"{where}: 'expect' names {{{name}}}, which no fact or claim holds")
    if computed or not _is_text(row.get("command")):
        return
    counts = [name for entry in _spec_strings(row.get("expect")) for name in re.findall(r"^\s*[<>]?= \{((?:fact|claim):[^{}]+)\}", entry)]
    for name in dict.fromkeys(counts + ([single[1]] if single else [])):
        other = (_cited(name, up, task) or {}).get("command")
        # A fact is measured from the project root, and a claim from the folder of the task.
        folder = row.get("folder") or (task.get("folder") if name.startswith("fact:") else None)
        if _is_text(other) and not _counts_alike(row["command"], other, folder if _is_text(folder) else None, _is_powershell(row, task)):
            errors.append(f"{where}: 'expect' takes its number from {{{name}}}, whose command has another program, flag or path, so it counts "
                          f"something else: {_quoted(other)} against {_quoted(row['command'])}. State the arithmetic in 'expect_from', such as "
                          f"`{{{name}}} + 2`, or give the command a fact of its own")


# The endings of a file that a program executes as it stands.
EXECUTED = {".ipynb", ".sql", ".py", ".sh", ".bash", ".zsh", ".ps1", ".bat", ".cmd", ".js", ".mjs", ".cjs", ".ts", ".rb", ".pl", ".php", ".r", ".lua"}
# Programs that read, compare or format a file and run nothing of it.
READERS = {*SHELL_WORDS, *_SEARCHES, *FILTERS, "cd", "pwd", "ls", "dir", "wc", "find", "diff", "cmp", "comm", "uniq", "stat", "file", "less", "more", "nl", "od",
           "xxd", "du", "jq", "yq", "git", "touch", "cp", "mv", "rm", "mkdir", "cksum", "md5sum", "sha1sum", "sha256sum", "py_compile", "compileall", "json.tool",
           "tokenize", "ruff", "flake8", "pylint", "mypy", "pyright", "black", "isort", "pycodestyle", "bandit", "eslint", "prettier", "tsc", "shellcheck", "shfmt",
           "sqlfluff", "sqlfmt", "nbqa", "nbstripout", "select-string", "get-content", "get-item", "get-childitem", "get-filehash", "test-path",
           "compare-object", "measure-object", "resolve-path", "write-output", "write-host", "invoke-scriptanalyzer"}
# The option with which an interpreter tests the syntax only.
SYNTAX_ONLY = {"node": ("--check", "-c"), "php": ("-l",), "ruby": ("-c",), "perl": ("-c",), **dict.fromkeys(SHELLS, ("-n",))}
# Programs that start the program behind them: the verbs in front of it, or none, and the options with a value behind them.
LAUNCHERS = {
    "npx": ((), {"-p", "--package"}), "bunx": ((), {"-p", "--package"}), "uvx": ((), {"-p", "--from", "--with"}),
    "uv": ((("run",), ("tool", "run")), {"-p", "--from", "--with", "--with-editable", "--with-requirements", "--env-file", "--extra", "--group", "--only-group", "--package"}),
    "poetry": ((("run",),), {"-P"}), "pipenv": ((("run",),), {"--pypi-mirror"}), "pipx": ((("run",),), {"--spec", "--pip-args"}),
    "hatch": ((("run",),), {"-e", "--env", "-p"}), "pnpm": ((("exec",), ("dlx",), ("run",)), {"-F"}), "npm": ((("exec",),), {"-w", "--workspace", "-p", "--package"}),
    "yarn": ((("exec",), ("dlx",)), {"-p", "--package"}),
}
# The options of an interpreter that take the next word as their value.
PYTHON_VALUES = re.compile(r"-[WX]")


def _behind_options(words, valued):
    """The words from the first one that is neither an option nor the value of one."""
    k = 0
    while k < len(words) and words[k].startswith("-"):
        if words[k] == "--":
            return words[k + 1:]
        k += 2 if words[k] in valued else 1
    return words[k:]


def _launched(words):
    """The words from the program on that a launcher such as `uv run` starts, without a version such as that of `ruff@0.16`."""
    while words and words[0] in LAUNCHERS:
        verbs, own = LAUNCHERS[words[0]]
        valued = FRONT_VALUES | own
        rest = _behind_options(words[1:], valued)
        if verbs:
            verb = next((verb for verb in verbs if tuple(rest[:len(verb)]) == verb), None)
            if verb is None:
                return words
            rest = _behind_options(rest[len(verb):], valued)
        words = [re.sub(r"(?<=.)@.*", "", word) if k == 0 else word for k, word in enumerate(rest)]
    return words


def _executes(command, powershell=False):
    """A program of the command does more than read text, so it can run a file. An unknown program counts."""
    for part in _scan(command, powershell).parts:
        words = _launched(list(part.bare))
        python = bool(words) and re.fullmatch(r"py(?:thon)?[\d.]*", words[0]) is not None
        valued = PYTHON_VALUES if python else SHELL_VALUES if words and words[0] in SHELLS else None
        operand = next((k for k in range(1, len(words)) if not words[k].startswith("-") and not (valued and valued.fullmatch(words[k - 1]))), len(words))
        front = words[1:operand]
        if python and words[operand - 1] == "-m":
            words, front = words[operand:], []
        if not words or words[0].startswith("((") or words[0].lower() in READERS:
            continue
        if words[0] in SHELLS and any(re.fullmatch(r"-[a-z]*c|-command", word, re.IGNORECASE) for word in front):
            continue  # the scan holds the commands of its script too
        # Behind a script `--version 2` is an argument of its own, and only pytest knows `--co`.
        interprets = python or words[0] in SYNTAX_ONLY
        if "--help" in words or words[-1] == "--version" or (interprets and "--version" in front) or set(SYNTAX_ONLY.get(words[0], ())) & set(front):
            continue
        tester = next((k for k, word in enumerate(words) if word in ("pytest", "py.test")), len(words))
        if {"--collect-only", "--co"} & set(words[tester:]):
            continue
        if "nbconvert" in words[0] + " ".join(words[1:2]) and "--execute" not in words:
            continue
        return True
    return False


# The options behind which a test runner takes the name of a test.
SELECTS = {"-k", "-t", "-g", "-run", "--run", "--test", "--tests", "--grep", "--filter", "--testNamePattern"}


def _names_part(text, part):
    """The name of a part stands in a text as a word of its own."""
    return re.search(rf"(?<!\w){re.escape(part)}(?!\w)", text) is not None


def _runs_part(command, part, powershell=False):
    """A command names a part. The first plain word behind a program is its verb, as in `npm run build`, and names none."""
    for one in _scan(command, powershell).parts:
        words = _launched(list(one.bare))
        verb = next((k for k in range(1, len(words)) if not words[k].startswith("-")), None)
        if any(_names_part(word, part) and not (k == verb and word == part and words[k - 1] not in SELECTS) for k, word in enumerate(words)):
            return True
    return False


def _lint_executed(task, where, errors, up):
    """Each output that a program executes owes a check that runs it, or a criterion that says why nothing can."""
    criteria, files = _rows(task, "criteria"), [path for path, _new in _own_files(task)]
    for at, out in _located(task, "outputs", where):
        path = out.get("path")
        if not _is_text(path) or out.get("action") not in ("create", "edit"):
            continue
        endings = out["endings"] if path.endswith("/") and _is_texts(out.get("endings")) else [Path(path).suffix]
        if not EXECUTED & {ending.lower() for ending in endings}:
            continue
        changes = [change for change in _rows(task, "changes") if any(o is out for o in _home_outputs(change, task, up))]
        serves = {row.get("criterion") for row in [*_rows(out, "holds"), *changes] if _is_text(row.get("criterion"))}
        parts = [str(name).split("(")[0].strip() for name in [*(p.get("name") for p in _rows(out, "holds")), *(c.get("new") for c in changes)]
                 if _is_text(name)]
        own = [path, *_split_paths(out)]

        def named(text, own=own):
            return any(_names_file(text, name, up, above=True) for name in own)

        def proven(entry, parts=parts):
            """An entry of `proves` names the output, or a part of it and no other file of the task."""
            return named(entry) or (any(part and _names_part(entry, part) for part in parts) and not any(_names_file(entry, name, up) for name in files))

        settled = False
        for criterion in criteria:
            linked = len(criteria) == 1 or _criterion_id(criterion, task) in serves
            for check in _rows(criterion, "checks"):
                command = check["command"] if _is_text(check.get("command")) else _claimed_command(check, up) or ""
                proves, powershell = list(_spec_strings(check.get("proves"))), _is_powershell(check, task)
                spoken = [name for name in files if command and _names_file(command, name, up, above=True)]
                # A test file that the task writes stands for the modules of the same criterion.
                speaks = any(map(proven, proves)) or (command and (named(command) or any(part and _runs_part(command, part, powershell) for part in parts))) or (
                    linked and not proves and (not spoken or any(path_kind(name) == "code" for name in spoken)))
                settled = settled or bool(speaks and ((command and _executes(command, powershell))
                                                      or _has(criterion, "static_because")))
            settled = settled or (linked and _has(criterion, "static_because"))
        if not settled:
            errors.append(f"{at}: no check runs {path}, and a program executes it, so a search of its text proves nothing about its result. Add a check "
                          "whose program runs it on a named input and whose command or `proves` names it, such as `python -m pytest "
                          "tests/test_load.py`, or say in `static_because` of its criterion why nothing can run it")
