#!/usr/bin/env python3
"""The checks of `plan_checks.py` on the wording of a sentence.

Each check reads the authored sentences of `plan_texts.py` and warns. No check reads code marks, quotes, headings and the statement of a quote.

* vague-bound: a word without a limit, such as near, several, recent, enough or `as needed`. A number beside the word is its limit. The reasons
  and the inputs of cases are left out, because they order nothing. At `lint` the check reads the files of `design` too. At another
  moment it is incomplete for a plan with such a file, so its older hits stay open.
* open-option: `either ... or`, `or` between two actions, optionally, TBD or `if preferred` in a step or in the text below it. An `if_fails` of the
  step or an outcome of a criterion of the task settles it when it names a word of the options, or a name
  that they hold in code marks or quotes. Nothing settles a TBD.
* loose-mandate: must, never, halt or stop in a sentence that names no item, step or gate. `never` in front of a verb with an s states a fact. The texts that belong to one by their field are left
  out: items, criteria, gates, outcomes, endings, reasons, and a step with `covers`.
* cut-sentence: a criterion, or a paragraph below a heading with `Notes`, that has no full stop or an ellipsis, or that ends in a word such as or, and, either.
  A list item of the notes may lack the full stop. One inside the closing quote counts.
* premise-phrase: a phrase of lint Check 42 of `lint_gate_checks_dispatch.py`, which is not called for a session with a fields copy, or one that
  excuses a red result, such as `known to fail`.

`vague_words(text)` gives the words without a limit of one sentence. `vague_lines(name, text)` gives [(record, words)] for a design file.

What it cannot see: a vague sentence without a word of the lists, two options in two sentences, `or` between two actions behind a relative clause, a
verb that is not in `ACTIONS`, whether a number beside a vague word limits it, and a text in another language than English.
"""

from __future__ import annotations

import sys

sys.dont_write_bytecode = True  # an installed plugin must not grow scripts/__pycache__

import os
import re
from pathlib import Path

from lint_verification_gates import SEVERITY_WARNING
from plan_texts import BLANK, TEXT_MOMENTS, sample, texts_of, told, unquoted, words

REASONS = frozenset({"answers.reason", "items.reason", "session.mode_reason", "tasks.agent_reason", "depends_on.why", "untouched.why", "dismiss.why",
                     "criteria.static_because", "checks.exempt", "claims.unverified", "changes.defect", "over_limit.why", "omit_sections.reason", "plan.ordering"})
# A text of these fields belongs to an item, a criterion, a gate or the ending of a step.
BOUND = frozenset({"items.statement", "items.default", "items.answer", "items.owed_when", "criteria.text", "outcomes.then", "gates.hands", "steps.if_fails",
                   "reads.if_absent", "cases.result", "stops.leaves", "effects.undo", "checks.method", "dependencies.needs", "outputs.when"})
UNREAD = frozenset({"heading", "name", "callout", "code"})
NUMBER = r"(?:\d[\d.,]*\s*%?|two|three|four|five|six|seven|eight|nine|ten|eleven|twelve|twenty|hundred|thousand|half|\{(?:fact|claim):[^{}]*\})"

VAGUE = words("near", "nearby", "several", "various", "recent", "recently", "enough", "sufficient", "sufficiently", "reasonable", "reasonably", "a few", "a couple of",
              "a handful of", "a lot of", "as needed", "as necessary", "as required", "as appropriate", "if needed", "if necessary", "if required", "if appropriate",
              "where needed", "where necessary", "where appropriate", "when needed", "when necessary", "when appropriate", "etc", "and so on", "and the like")
NOT_VAGUE = re.compile(r"\b(?:most recent(?:ly)?|(?:not|than) (?:several|enough|sufficient)|near miss(?:es)?|(?:is|are|was|were) (?:enough|sufficient))\b", re.IGNORECASE)
# A number that names a thing sets no limit.
NAMED_NUMBER = re.compile(r"\b(?:step|task|criterion|check|layer|sprint|session|phase|part|section|option|case|version)s? \d[\d.]*", re.IGNORECASE)
LIMIT = re.compile(rf"(?<![\w.-]){NUMBER}(?![\w-])", re.IGNORECASE)

ACTIONS = ("add|apply|ask|build|call|change|check|choose|clean|close|collect|combine|compare|compute|convert|copy|correct|count|create|cut|define|delete|"
           "describe|document|drop|edit|exclude|explain|export|extend|extract|fix|gather|generate|give|group|handle|ignore|import|include|insert|inspect|"
           "install|join|keep|leave|list|load|log|make|mark|measure|merge|move|name|note|omit|open|order|pass|patch|pick|place|print|prove|put|raise|"
           "read|rebuild|record|reduce|refactor|refuse|reject|remove|rename|repair|replace|report|rerun|reset|resolve|restore|retry|return|reuse|revert|"
           "review|rewrite|run|save|scan|search|select|send|set|show|shorten|skip|sort|split|start|state|stop|store|sum|switch|take|test|trim|turn|type|"
           "undo|unify|update|use|validate|verify|wrap|write")
CONDITION = r"(?:if|when|whenever|unless|until|whether|where|while|once|after|before|that|which|who|whose|to|can|cannot|may|might|must|should|would|could|will|not|never|no|nor|without)"
# What stands behind a verb and not behind a noun of the same spelling, as in "a lint or test command".
_OBJECT = rf"\s+(?:the|an?|it|them|each|every|all|this|these|those|its|their|one|no|both|another|only|[{BLANK}{{\d])"
# A sentence, a comma, `and` or `then` opens a clause.
OPENS = r"(?:^|[,;:]\s+|\b(?:and|then|also|first|next|finally)\s+)"
EITHER = re.compile(rf"{OPENS}(?:{ACTIONS})\b(?P<front>[^;:.]*?)\beither\s+(?P<one>.+?)\s+or\s+(?P<two>.+)", re.IGNORECASE)
_SECOND = rf",?\s+or\s+(?:else\s+)?(?P<two>(?:{ACTIONS})(?:{_OBJECT}|[ .,;]*$).*)"
OR_ACTION = re.compile(rf"{OPENS}(?:either\s+)?(?P<one>(?:{ACTIONS})\b[^;:.]*?){_SECOND}", re.IGNORECASE)
# `Either rename the key or its value.` The object tells the verb from a noun, as in "either test or lint reports it".
EITHER_ACTION = re.compile(rf"{OPENS}either\s+(?P<one>(?:{ACTIONS}){_OBJECT}[^;:.]*?)\s+or\s+(?P<two>.+)", re.IGNORECASE)
OPTIONAL = re.compile(r"(?<![\w-])optionally(?![\w-])\s*,?\s*(?P<two>.*)", re.IGNORECASE)
PREFERRED = words("if preferred", "if desired", "if you prefer", "if you like", "if you want", "if wanted", "as you prefer", "as you like", "as preferred", "as desired")
TBD = re.compile(r"(?<![\w-])(?:TBD|TBC|to be (?:decided|determined|defined|confirmed))(?![\w-])")
NAMES_TBD = re.compile(r"\b(?:no|each|every|any|a|the|of|without|for|holds?|word|marker)\s+\Z", re.IGNORECASE)
SMALL_WORDS = frozenset(re.findall(r"\w+", "this that with from into them they then than each every both same other file files row rows line lines step task tests test have will "
                                   "their there where which when"))

MANDATE = re.compile(r"(?<![\w-])(?:(?<!a )must|(?<!is )(?<!are )(?<!was )(?<!were )(?<!has )(?<!have )(?<!had )never(?!\s+\w*[^\Ws]s\b))(?![\w-])|"
                     r"(?<![\w-])(?<!the )(?<!full )(?<!a )(?:stop|halt)(?![\w-])(?=\s*(?:$|[.,;:!)]|(?:and|if|when|unless|before|after|until|here|there|at once|immediately|"
                     r"(?:the|this) (?:task|work|run|session|sprint|build|dispatch))\b))", re.IGNORECASE)
# An id has capitals. The names v2, s3 and h1 are none.
NAMES_AN_ID = re.compile(r"\b(?i:steps?|criteri(?:on|a)|gates?|tasks?|checks?|items?) (?:[A-Z]+[\w.-]*\d|\d)|\bS\d{2,}-\d{2,}|(?<![\w.-])[A-Z]{1,2}\d+(?:\.\d+)*(?![\w-])|\{(?:fact|claim):")

ELLIPSIS = re.compile(r"\u2026|(?<![\w./\\])\.{3}(?![\w./\\])|(?<=\w)\.{3}(?=\s|$)")
LAST_WORD = re.compile(r"(?:^|[\s,;])(or|and|either|neither|nor|but|the|an|because|than)[\s.,;:]*$", re.IGNORECASE)
CLOSED = re.compile(rf"[.!?:][)\]\"'*_\u201d\u2019{BLANK}]*$")
# A quoted sentence with its own full stop, or one of two words or more in a code span. An ellipsis and a pattern such as `a.` close nothing.
CLOSED_INSIDE = re.compile(r"(?:[^\s.][.!?][\"'\u201d\u2019]|\s[^`]*\w[.!?]`+)[)\]\"'*_\u201d\u2019]*$")

EXCUSE = re.compile(
    r"(?<![\w-])(?:any (?:failures?|errors?|red (?:tests?|results?|checks?)) (?:is|are)\b(?!\s+(?:an? (?:halt|stop|error|finding|defect|fault|blocker|failure|regression)|"
    r"reported|recorded|returned|named|listed|counted|fixed|repaired|real|new|yours|blocked|not)\b)"
    r"|known to (?:fail|be (?:red|flaky|broken))|(?:is|are) (?:an? )?known (?:failures?|issues?|problems?)"
    r"|(?:ignore|disregard|skip over) (?:the |any |this |these |a |all )?(?:other |remaining |old )?(?:failures?|failing|failed|errors?|red)"
    r"|(?:failures?|errors?|red (?:tests?|results?)) (?:can|may) be ignored|(?:failures?|errors?) (?:is|are) (?:fine|ok|okay|acceptable|harmless|unrelated|pre-existing|normal))(?![\w-])",
    re.IGNORECASE)
DENIED = re.compile(r"\b(?:no|not|never|nobody|none|without|cannot)\b|n't\b", re.IGNORECASE)


def _read(plan, *left_out):
    skipped = UNREAD.union(*left_out)
    for record in plan.texts:
        if record.kind not in skipped and not (record.kind == "claims.statement" and record.row.get("kind") == "quote"):
            yield record, unquoted(record.text)


def _listed(found):
    return ", ".join(f"'{word}'" for word in dict.fromkeys(found))


# ---- vague-bound

def vague_words(text):
    """The words without a limit of a sentence. A number up to five words away in the same clause is a limit."""
    clean, found = unquoted(text), []
    clean = NAMED_NUMBER.sub(lambda named: BLANK * len(named[0]), clean)
    free = NOT_VAGUE.sub(lambda form: BLANK * len(form[0]), clean)
    for hit in VAGUE.finditer(free):
        before = re.split(r"[;:]\s|\.\s", clean[:hit.start()])[-1].split()[-5:]
        behind = re.split(r"[;:]\s|\.\s", clean[hit.end():])[0].split()[:6]
        if not LIMIT.search(" ".join(before)) and not LIMIT.search(" ".join(behind)):
            found.append(" ".join(hit[0].split()))
    return found


def vague_lines(name, text):
    return [(record, found) for record in texts_of(name, text) if record.kind not in UNREAD and (found := vague_words(record.text))]


def _vague_bound(plan):
    rows = [(record, found) for record, _clean in _read(plan, REASONS, {"cases.given"}) if (found := vague_words(record.text))]
    designs = _design_files(plan)
    if designs and plan.at != "lint":
        plan.incomplete("it reads the files of `design` at lint only")
    for name in designs if plan.at == "lint" else ():
        path = plan.root / os.path.expanduser(name)
        try:
            text = path.read_bytes().decode("utf-8-sig")
        except (OSError, UnicodeDecodeError, ValueError) as exc:
            plan.incomplete(f"nobody can read {name}, a file of `design`: {type(exc).__name__}")
            continue
        rows += vague_lines(name, text)
    for record, found in rows:
        yield told(plan, record, f"{_listed(found)} has no limit, so two readers stop at different places. Give the number, the name or the condition that ends it")


def _design_files(plan):
    from scaffold_plan import _is_text, plain_path
    held = plan.spec.get("design")
    names = [str(plain_path(name)).replace("\\", "/").removeprefix("./") for name in (held if isinstance(held, list) else [held]) if _is_text(name)]
    return [name for name in dict.fromkeys(names) if name and _is_file(plan.root / os.path.expanduser(name))]


def _is_file(path):
    try:
        return Path(path).is_file()
    except PermissionError:
        return True  # it may be one, and its reader says that nobody can open it
    except (OSError, ValueError):
        return False


# ---- open-option

def _options(clean):
    """(the word that leaves the choice open, the places of its options as (start, end), or None for a TBD) for each open option of a sentence."""
    found = []
    if (hit := EITHER.search(clean)) and not re.search(rf"\b{CONDITION}\b", hit["front"], re.IGNORECASE):
        found.append(("either", [hit.span("one"), hit.span("two")]))
    elif (hit := OR_ACTION.search(clean) or EITHER_ACTION.search(clean)) and not re.search(rf"\b{CONDITION}\b", clean[:hit.end("one")], re.IGNORECASE):
        found.append(("or", [hit.span("one"), hit.span("two")]))
    if hit := OPTIONAL.search(clean):
        found.append(("optionally", [hit.span("two")]))
    if hit := PREFERRED.search(clean):
        found.append((hit[0], [(0, len(clean))]))
    found += [(hit[0], None) for hit in TBD.finditer(clean) if not NAMES_TBD.search(clean[:hit.start()])]
    return found


def _content(text):
    return {word[:5] for word in re.findall(r"[^\W\d_]{4,}", text.casefold()) if word not in SMALL_WORDS}


def _settles(said, places, text, clean):
    """Whether a text names one of the options at these places of a sentence. In `clean` its code spans and quotes are blank."""
    named, plain, own = _content(said), set(), []
    for start, end in places:
        plain |= _content(clean[start:end])
        hidden = [text[start + run.start():start + run.end()].strip("`\"'\u201c\u201d\u2018\u2019 ") for run in re.finditer(rf"{BLANK}+", clean[start:end])]
        if any(f"`{name}`" in said or (len(name) > 1 and re.search(rf"(?<!\w){re.escape(name)}(?!\w)", said, re.IGNORECASE)) for name in hidden if name):
            return True
        own.append(_content(" ".join(hidden)))
    # A word that both names share, such as the `load` of `load_alpha` and `load_beta`, chooses none of them.
    return bool((plain | set().union(*own) - (set.intersection(*own) if len(own) > 1 else set())) & named)


def _open_option(plan):
    from scaffold_plan import _rows
    for record, clean in _read(plan):
        if record.kind != "steps.text" and not (record.row and record.task):
            continue
        if record.kind.startswith(("reads.", "criteria.", "checks.", "cases.")) or not any(record.row is step for step in _rows(record.task, "steps")) or record.kind == "steps.if_fails":
            continue
        settled = [record.row.get("if_fails")] + [outcome.get(key) for criterion in _rows(record.task, "criteria") for outcome in _rows(criterion, "outcomes") for key in ("value", "then")]
        said = " ".join(text for text in settled if isinstance(text, str))
        found = [word for word, places in _options(clean) if places is None or not _settles(said, places, record.text, clean)]
        if found:
            yield told(plan, record, f"{_listed(found)} leaves the choice to the runner. Name the one action, or say in `if_fails` of the step or in `outcomes` of a criterion which "
                       "one counts when")


# ---- loose-mandate

def _known_ids(plan):
    from scaffold_plan import _rows
    rows = [*_rows(plan.spec, "items"), *(gate for own in plan.sessions for gate in _rows(own.data, "gates"))]
    names = {str(row["id"]).strip() for row in rows if row.get("id")}
    names |= {re.sub(r"^S\d+-\d+\.", "", name) for name in names}
    return re.compile(rf"(?<![\w.-])(?:{'|'.join(map(re.escape, sorted(filter(None, names), key=len, reverse=True)))})(?![\w-])") if names - {""} else None


def _loose_mandate(plan):
    known = _known_ids(plan)
    for record, clean in _read(plan, REASONS, BOUND, {"cases.given", "claims.statement", "claims.counted", "facts.counted"}):
        if record.kind == "steps.text" and record.row.get("covers"):
            continue
        found = [hit[0].casefold() for hit in MANDATE.finditer(clean)]
        if found and not NAMES_AN_ID.search(record.text) and not (known and known.search(record.text)):
            yield told(plan, record, f"{_listed(found)} stands in a sentence that names no item, step or gate, so nothing proves it. Name the id behind the sentence, give the step the item "
                       "in `covers`, or type the rule as an item")


# ---- cut-sentence

def _cut_sentence(plan):
    for record, clean in _read(plan):
        note = record.kind in ("line", "item") and re.search(r"\bnotes?\b", record.field, re.IGNORECASE)
        if record.kind != "criteria.text" and not note:
            continue
        last = record.whole.endswith(record.text)
        said = None
        if ELLIPSIS.search(clean):
            said = "has an ellipsis"
        elif last and (hit := LAST_WORD.search(clean)):
            said = f"ends in '{hit[1]}'"
        elif last and record.kind != "item" and not CLOSED.search(clean) and not CLOSED_INSIDE.search(record.text):
            said = "has no full stop"
        if said:
            yield told(plan, record, f"the sentence {said}, so nobody knows whether its end is missing. Write the whole sentence and close it with a full stop")


# ---- premise-phrase

def _premise_phrase(plan):
    from lint_gate_checks_dispatch import _PREMISE_RE
    for record, clean in _read(plan):
        if premise := _PREMISE_RE.search(clean):
            yield told(plan, record, f"'{premise[0]}' tells the runner what it will find, and the runner then returns it. State what is measured, or give the premise as a claim with its proof")
        elif (excuse := EXCUSE.search(clean)) and not DENIED.search(clean[:excuse.start()]):
            yield told(plan, record, f"'{excuse[0]}' excuses a red result before anybody saw it. Name the test and its cause as a claim, or say what the runner does with a failure")


# ---- the list

def _step(text, **more):
    return sample({"steps": [{"text": text}], **more})


def _proven(text):
    return sample({"steps": [{"text": "Write the rows."}], "criteria": [{"id": "C1", "text": text, "checks": []}]})


CHECKS = tuple({"id": name, "versions": (2,), "moments": TEXT_MOMENTS, "severity": SEVERITY_WARNING, "run": run, "bad": bad, "good": good} for name, run, bad, good in (
    ("vague-bound", _vague_bound, _step("Fix the callers near the parser."), _step("Fix the callers in `tools/parse.py`.")),
    ("open-option", _open_option, _step("Fix the callers, either in place or in a helper."), _step("Fix the callers in a helper.")),
    ("loose-mandate", _loose_mandate, _step("The rows must keep their order."), _step("The rows must keep their order, as G1 says.")),
    ("cut-sentence", _cut_sentence, _proven("Each row has a key and"), _proven("Each row has a key.")),
    ("premise-phrase", _premise_phrase, _step("Run the tests. Any failure is an old one."), _step("Run the tests. Any failure is reported with its test.")),
))
