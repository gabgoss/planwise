"""Test one value of a build spec against the form that its schema gives. `scaffold_plan.py` offers these functions again.

* `_keys(obj, kind, ...)`: the keys of one object, by the schema of its version. It is true when each key that is always owed can be read.
* `_form(...)`: one value of version 2, and the objects that it holds.
* `_name`, `_list_of`, `_number`, `_pairs`, `_optional`, `_version`: the forms that both versions share.
* `_found_config(root)`: the config of a project root.
"""

import sys

sys.dont_write_bytecode = True  # an installed plugin must not grow scripts/__pycache__

import json
import re
from pathlib import Path

from plan_names import load_render_config
from plan_owed import missing_key
from plan_schema_2 import COMPUTED, DROPPED, FORMS, SCHEMA
from plan_spec_base import ALWAYS, NAME_RE, When, _has, _is_text, _place
from scaffold_render import TEMPLATE_FILES, is_int


def _keys(obj, kind, where, errors, version=1, up=None):
    """Test one object against the schema of its version; True when each key that is always owed can be read.

    Version 2 also tests the form of each value and visits each object below this one. `up` maps the kinds
    of the objects around this one, and "config", to their values, for the conditions of `SCHEMA_2`.
    """
    if not isinstance(obj, dict):
        errors.append(f"{where}: expected an object, got {json.dumps(obj, ensure_ascii=False)}")
        return False
    if version == 2:
        return _keys_2(obj, kind, where, errors, {**(up or {}), kind: obj})
    required, optional = SCHEMA[version][kind]
    for k in sorted(required - obj.keys()):
        errors.append(f"{where}: missing required key '{k}'")
    for k in sorted(obj.keys() - required - optional):
        errors.append(f"{where}: unknown key '{k}' (the spec is metadata only and declares no headings)")
    return not (required - obj.keys())


def _keys_2(obj, kind, where, errors, up):
    schema, usable = SCHEMA[2][kind], True
    for k in obj:
        if k in DROPPED.get(kind, ()):
            errors.append(f"{where}: key '{k}' belongs to version 1; version 2 takes {DROPPED[kind][k]}")
        elif k not in schema and k not in COMPUTED.get(kind, ()):
            errors.append(f"{where}: unknown key '{k}' (the keys are {', '.join(schema)})")
    for k, (form, *clauses) in schema.items():
        # Another rule tests a key without a form, so a list of sprints, sessions or tasks may stand empty here.
        if k not in obj or (form is not None and not _has(obj, k)):
            why = next((c for c in clauses if c == ALWAYS or (isinstance(c, When) and c.test(obj, up))), None)
            if why:
                errors.append(missing_key(where, k, up, form, why))
                usable = usable and why != ALWAYS
            continue
        if form is not None and not _form(obj[k], k, form, where, errors, up) and ALWAYS in clauses:
            usable = False
    return usable


def _form(value, key, form, where, errors, up):
    """Test one value of version 2 against its form, and visit the objects it holds."""
    below = re.search(r"[\[{](.+)[\]}]", form) if isinstance(form, str) else None
    if isinstance(form, tuple):
        what, ok = f"one of {', '.join(form)}", value in form
    elif below is None:
        what, ok = FORMS[form][0], FORMS[form][1](value)
    elif form.startswith("["):
        what, ok = "a list of objects", isinstance(value, list)
    else:
        what = "an object" if form.startswith("{") else "a non-empty string or an object"
        ok = isinstance(value, dict) or (form.startswith("text") and _is_text(value))
    if not ok:
        errors.append(f"{where}: '{key}' must be {what}, got {json.dumps(value, ensure_ascii=False)}")
    elif isinstance(value, dict):
        _keys(value, below[1], f"{where}.{key}", errors, 2, up)
    elif below and isinstance(value, list):
        for k, row in enumerate(value):
            _keys(row, below[1], f"{where}.{key}[{k}]", errors, 2, up)
    return ok


def _name(obj, key, where, errors):
    if not NAME_RE.match(str(obj.get(key, ""))):
        errors.append(f"{where}: '{key}' must be PascalCase letters and digits, got {json.dumps(obj.get(key))}")


def _list_of(obj, key, where, errors, what, item_ok=None, nonempty=False):
    """Check that obj[key] (default []) is a list whose items pass item_ok; quote the value when not."""
    value = obj.get(key, [])
    if (not isinstance(value, list) or (nonempty and not value)
            or (item_ok is not None and not all(item_ok(v) for v in value))):
        errors.append(f"{where}: '{key}' must be {what}, got {json.dumps(value, ensure_ascii=False)}")
        return False
    return True


def _number(obj, label, where, errors, taken, rows=None, on_disk=()):
    """An integer `number`, unique among its siblings (a duplicate gives two files one path).

    `rows` is the list that holds the object, and only version 2 passes it. The numbers of that list have no
    gap. They start at 1, or at a number whose lower numbers all stand in `on_disk`.
    """
    n = obj["number"]
    if not is_int(n):
        errors.append(f"{where}: 'number' must be an integer, got {json.dumps(n, ensure_ascii=False)}")
        return
    if n in taken:
        errors.append(f"{where}: duplicate {label} number {n}; each {label} needs its own number, "
                      "or two rendered files share one path")
    elif rows is not None:
        place = _place(obj, rows)
        before = rows[place - 2].get("number") if place > 1 and isinstance(rows[place - 2], dict) else None
        owed = before + 1 if is_int(before) else n
        if place == 1:
            owed = next(k for k in range(1, len(on_disk) + 2) if k == n or k not in on_disk)
        if n != owed:
            errors.append(f"{where}: 'number' is {n} and must be {owed}; the {label} numbers count from 1 without a "
                          "gap, or go on after the numbers in the plan folder")
    taken.add(n)


def _pairs(spec, numbers, errors):
    if not _list_of(spec, "parallel_pairs", "plan", errors, "a list of [sprint number, sprint number] pairs"):
        return
    for pair in spec.get("parallel_pairs", []):
        # Element types first: set() over an unhashable element would raise, not report.
        ok = (isinstance(pair, list) and len(pair) == 2 and all(is_int(n) for n in pair)
              and pair[0] != pair[1] and set(pair) <= numbers)
        if not ok:
            errors.append(f"plan.parallel_pairs: {json.dumps(pair, ensure_ascii=False)} is not a pair of "
                          "two different declared sprint numbers")


def _optional(obj, kinds, opt, where, errors):
    if not _list_of(obj, "optional_sections", where, errors, "a list of section names",
                    item_ok=lambda v: isinstance(v, str)):
        return
    allowed = set().union(*(opt[k] for k in kinds))
    for name in obj.get("optional_sections", []):
        if name not in allowed:
            errors.append(f"{where}: optional_sections entry {json.dumps(name)} is not an OPTIONAL "
                          f"section of {' or '.join(TEMPLATE_FILES[k] for k in kinds)}")


def _version(obj, default, where, errors):
    """The schema version an object names, `default` when it names none, or None after an error."""
    version = obj.get("spec_version", default) if isinstance(obj, dict) else default
    if is_int(version) and version in SCHEMA:
        return version
    errors.append(f"{where}: 'spec_version' must be one of {', '.join(map(str, SCHEMA))}, the versions this "
                  f"plugin knows, got {json.dumps(version, ensure_ascii=False)}")
    return None


def _found_config(root):
    """The config of a project root, or None. The search never leaves the root."""
    import config_loader
    return load_render_config(config_loader.find_config_upward(Path(root), stop_at=Path(root)))
