#!/usr/bin/env python3
"""Write the fact `own_ids` into a merged spec: one search pattern for every private id of the plan.

A command or a gate cites it as `{fact:own_ids}`, and nobody types the pattern. The rule `own_ids` of `derive` builds it again on each call, so a
new item joins it. A plan that defines a fact with this id is refused, also with the id of a session in front.
A plan of version 1 holds no facts of its own, so there each session of version 2 gets the fact, as `S01-02.own_ids`.

The pattern is an extended one, which `grep -E`, the native search and Python read alike. It holds, each as a whole word:

* the abbreviation of the plan, and the id of a session or a task with or without it, in upper and in lower case
* the id of each item and its form in lower and in upper case. The id of an item of one session counts without its session too
* the names of the plan folder, of the sprint folders and of the session folders, as they stand, and also as the name caps of the config cut them
* the value of each fact of the kind `name` that no file outside the planwise folder holds. A name that a task writes into such a file ships
  with it, and so does the path of such a file
* the abbreviation of each other plan of the plans index and of the plan folders, in lower case only in front of the number of a sprint,
  because a short one is often a word of its own

A quote, a backtick, a caret, a backslash and a square bracket in a name become a point, which matches any sign. So the pattern can stand between
quotes in a shell.

What it cannot see: a plan that neither the index nor a folder below the plans folder shows, and an id in capitals and small letters mixed.
"""

from __future__ import annotations

import sys

sys.dont_write_bytecode = True  # an installed plugin must not grow scripts/__pycache__

import re
from pathlib import Path

from plan_fields import SESSION_PREFIX_RE, _files, _plain, _sessions, version_of

OWN_ID = "own_ids"
SESSION_FORM = r"[Ss][0-9][0-9]+-[0-9][0-9]+(-[0-9][0-9]+)?"
# The line of `matches_not`. With the kind and the source it tells the fact of the build from one that a planner typed.
NO_ID_LINE = "--"


def _escaped(name):
    """A name without a sign that a pattern or a quoted text of the shell reads."""
    return re.sub(r"[.+*?(){}|$]", lambda m: f"[{m[0]}]", re.sub(r"['\"`^\\\[\]]", "\0", name)).replace("\0", ".")


def _whole(form, name):
    """A form that matches a name as a whole word. An end that is no letter has no edge."""
    front, back = (r"\b" if re.match(r"\w", name) else ""), (r"\b" if re.search(r"\w$", name) else "")
    return f"{front}{form}{back}"


def pattern_of(names, forms):
    """One extended pattern for the names, each as a whole word, and for the forms, which are patterns of whole words."""
    kept = sorted({name.strip() for name in names if name.strip()})
    words = [_escaped(name) for name in kept if re.match(r"\w", name) and re.search(r"\w$", name)]
    rest = [_whole(_escaped(name), name) for name in kept if not (re.match(r"\w", name) and re.search(r"\w$", name))]
    inside = "|".join([*words, *forms])
    return "|".join(filter(None, [rf"\b({inside})\b" if inside else "", *rest]))


def _in_both_cases(name):
    return {name, name.upper(), name.lower()}


def _other_plans(config):
    """The abbreviation of each plan of the generated index and of the plan folders."""
    plans = (config or {}).get("_plans_dir")
    if not plans:
        return set()
    import plan_preflight
    found = plan_preflight.folder_abbreviations(Path(plans))
    try:
        found |= plan_preflight.index_abbreviations(config, plan_preflight.index_shapes(config).get("plans", "absent"))
    except (plan_preflight.Unavailable, OSError, KeyError):
        pass  # no generated index, so the folders decide alone
    return found


def _folders(spec, config):
    """The names of the folders of a plan: as the build writes them, and as the author typed them, because a text can hold either."""
    from render_rows import session_dir, sprint_dir
    from scaffold_plan import _is_text, _rows, is_int
    from spawn_lists import built_spec

    def named(rows):
        return [{"number": row["number"], "name": row["name"].strip()} for row in rows if is_int(row.get("number")) and _is_text(row.get("name"))]

    yield spec.get("plan_name")
    sprints = _rows(spec, "sprints")
    sessions = [{**session, "tasks": []} for sprint in sprints for session in named(_rows(sprint, "sessions"))]
    typed = {"sprints": [*({**sprint, "sessions": []} for sprint in named(sprints)), {"number": 0, "name": "All", "sessions": sessions}]}
    for plan in (typed, built_spec(typed, config)):
        *own, holder = plan["sprints"]
        yield from map(sprint_dir, own)
        yield from (session_dir(holder, session).rpartition("/")[2] for session in holder["sessions"])


def _shipped_texts(config, root, tasks):
    """What stands in the files outside the planwise folder, and what the tasks write there: the paths and the names of their parts."""
    import scaffold_plan as sp
    from plan_part_rules import LARGEST_FILE
    home = Path((config or {}).get("_planwise_root") or root / "planwise")

    def shipped(key):
        return not (root / key).is_relative_to(home) or home == root

    for kind, _where, up in tasks:
        for out in sp._rows(up["task"], "outputs") if kind == "task" else ():
            if sp._is_text(out.get("path")) and shipped(key := sp._file_key(_plain(out["path"], up), up)):
                changes = [change for change in sp._rows(up["task"], "changes") if any(own is out for own in sp._home_outputs(change, up["task"], up))]
                yield "\n".join([key, *(_plain(str(row.get(name)), up) for name, rows in (("name", sp._rows(out, "holds")), ("new", changes)) for row in rows)])
    for key in filter(shipped, sorted(_files(config, root))):
        yield key
        try:
            if (root / key).stat().st_size <= LARGEST_FILE:
                yield (root / key).read_bytes().decode("utf-8", errors="replace")
        except OSError:
            continue


def _private_names(spec, config, root, tasks):
    """The values of the facts of the kind `name` that no shipped file holds."""
    from scaffold_plan import _is_text, _rows
    names = {fact["value"].strip() for fact in _rows(spec, "facts") if fact.get("kind") == "name" and _is_text(fact.get("value"))}
    forms = {name: re.compile(rf"(?<!\w){re.escape(name)}(?!\w)") for name in names}
    for text in _shipped_texts(config, root, tasks) if names and root else ():
        forms = {name: form for name, form in forms.items() if not (name in text and form.search(text))}
        if not forms:
            break
    return set(forms) if root else set()


def own_ids(spec, config, root, tasks, _last, errors, _notes):
    """The fact `own_ids`, or an error for a plan that defines it."""
    from scaffold_plan import _is_text, _located, _rows
    own = {}
    for at, fact in _located(spec, "facts", "plan"):
        name = fact["id"].strip() if _is_text(fact.get("id")) else ""
        if SESSION_PREFIX_RE.sub("", name) != OWN_ID:
            continue
        if (fact.get("kind"), fact.get("from"), fact.get("matches_not")) != ("pattern", "assumption", NO_ID_LINE):
            errors.append(f"{at}: 'id' is {name}, which belongs to the build. It writes the pattern of all private ids of the plan into this fact. "
                          f"Remove the fact, and cite {{fact:{OWN_ID}}}")
            return
        own[name] = fact
    abbrev = spec["abbrev"].strip() if _is_text(spec.get("abbrev")) else ""
    names = _in_both_cases(abbrev) | {name for name in _folders(spec, config) if _is_text(name)} | _private_names(spec, config, root, tasks)
    for item in _rows(spec, "items"):
        if _is_text(item.get("id")):
            names |= _in_both_cases(SESSION_PREFIX_RE.sub("", item["id"].strip()))
    others = sorted(_other_plans(config) - {abbrev})
    forms = [SESSION_FORM, *(f"{other.lower()}-s[0-9][0-9]+" for other in others)]
    value = pattern_of(names | set(others), forms)
    ids = [OWN_ID] if version_of(spec) == 2 else [f"{name}.{OWN_ID}" for _at, name, session in _sessions(spec) if version_of(spec, session) == 2]
    for name in ids if isinstance(spec.get("facts", []), list) else ():
        fact = {"id": name, "kind": "pattern", "value": value, "from": "assumption", "matches": f"{abbrev}-S01-01-01".lstrip("-"), "matches_not": NO_ID_LINE}
        if name in own:
            own[name].update(fact)
        else:
            spec["facts"] = [*spec.get("facts", []), fact]
