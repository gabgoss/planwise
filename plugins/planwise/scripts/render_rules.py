"""The rules that bind the files of a task, pasted into its task file.

`scaffold_render.py` puts the handlers of `TASK_RULES` into the list of the task file, in front of its own ones.
This module imports nothing from `scaffold_render`.

* `task_rules(plan, sprint, session, task, root, config=None, texts=())` gives the rules of a typed task as a list of `Rule(path, heading)`,
  each place once. The heading is "" for a whole file, else a heading line of the file such as `## Line Ends`. A rule comes from the `repos` entry
  of an output, from `.claude/rules/` when its `paths` match an output, or from a text of a step or a criterion, or one of `texts`, that names its file.
* `other_repositories(plan, sprint, session, task, root, config=None)` gives `{repository: [each output of the task in it]}` without the
  repository of the project. A repository that only loses a file to a move has an empty list. The keys start at the project root, and the outputs at the folder of their repository.
* `task_items(plan, sprint, session, task, root, config=None, texts=())` gives each item of the plan that the task file must hold and that no step prints: one
  whose id a text of the task, one of `texts` or an item that the task shows names, and each `flag` with the task in its `tasks`.
* `item_lines(items, plan, root)` gives the lines for these items.
* `relative_link(source, target, written)` gives the target of a link of the file `source` as the file `written` needs it.
* `body_of(env)` gives the body texts of the document of an environment, in the form of `parse_bodies` of `plan_build.py`. `t_rules` hands them
  to `task_rules` as `texts`.
* `from_home(path)` spells a path below the home folder with `~`.
* `t_rules` writes the pair `rules`: the items, each rule as a quote, so that no heading, table or fence of a rule changes the structure of
  the task file, and then the status, commit and peer lines of each other repository. It returns None for version 1 and for a task without any of them.

What it cannot see: a rule file that a text names without its folder, and a link that a rule writes as HTML.
"""

import os
import re
import shlex
import sys
from collections import namedtuple
from pathlib import Path

sys.dont_write_bytecode = True  # an installed plugin must not grow scripts/__pycache__

from frontmatter_parser import split_frontmatter_block
from markdown_parser import fenced_lines
from render_rows import (
    H,
    code_lines,
    consume,
    item_text,
    links_in,
    read_pair,
    session_dir,
)
from render_tables import code

Rule = namedtuple("Rule", "path heading")
RULE_FILE_RE = re.compile(r"(?<![\w.~:{}*<>/\\-])(?:[\w.~:{}-]+[/\\]+)*\.claude[/\\]+rules[/\\]+[\w./\\-]*\w\.md(?![\w/\\]|\.\w)")
# The target of a reference such as `[guide]: ../guide.md`.
REFERENCE_RE = re.compile(r"([\s>]*\[[^\]]+\]:\s*)(<[^<>]*>|\S+)")
REPOSITORY_LINES = (
    "Read `git -C {quoted} status --porcelain` before the first edit and after the last one. The status of the plan's repository says nothing about {repo}.",
    ("The orchestrator commits in {repo} apart from the plan's repository: {adding}"
     "`git -C {quoted} commit -m \"<message>\" -- {paths}`. Leave a file that the task did not write out of {which}."),
    "A changed path in {repo} that no output of this task names belongs to a peer. Leave it as it is and report it.")


# ---------------------------------------------------------------- the links

def relative_link(source, target, written):
    """The target of a link in the file `source`, spelled from the folder of the file `written`. Both files are absolute, or start at one folder.

    An address, an absolute path, a target that opens with a brace and an empty one stay as they are. The part behind `#` stays too,
    and a target that is only such a part names its own file.
    """
    from plan_fields import _from_root
    path, mark, part = target.partition("#")
    if not target or re.match(r"[A-Za-z][\w+.-]*:|[/\\{]", target):
        return target
    above, own = os.path.dirname(os.path.abspath(written)), os.path.abspath(source)
    if not path:
        return target if own == os.path.abspath(written) else f"{_from_root(own, above)}{mark}{part}"
    path = path.replace("\\", "/")
    found = _from_root(os.path.abspath(os.path.join(os.path.dirname(own), path)), above)
    return f"{found}{'/' if path.endswith('/') else ''}{mark}{part}"


def _relinked(lines, source, written):
    """The lines of a file with each link as the written file needs it. Code keeps its text."""
    def link(match):
        target = match[2]
        bare = target[1:-1] if target.startswith("<") else target
        moved = relative_link(source, bare, written)
        return f"{match[1]}{f'<{moved}>' if target.startswith('<') else moved}"

    fenced, out = code_lines(lines), []
    for k, line in enumerate(lines):
        if k not in fenced:
            line, last, pieces = REFERENCE_RE.sub(link, line, count=1) if REFERENCE_RE.match(line) else line, 0, []
            for m in links_in(line):
                pieces += [line[last:m.start()], m[0] if m[2].startswith("{") else link(m)]
                last = m.end()
            line = "".join((*pieces, line[last:]))
        out.append(line)
    return out


# ---------------------------------------------------------------- the search for the rules

def body_of(env):
    """The body texts of the task file of `env`: `fills` maps (name, number or None) to a text, and `sections` a heading to one. Both are empty without a body."""
    name = f"S{env.sprint['number']:02d}-{env.session['number']:02d}-{env.task['number']:02d}"
    return {"fills": {}, "sections": {}, **(env.bodies.get(name) or {})}


def from_home(path):
    """A path below the home folder with `~` in front, so that no plan file names the user. Any other path stays."""
    home = os.path.expanduser("~").replace("\\", "/").rstrip("/")
    return f"~{path[len(home):]}" if home and path.startswith(f"{home}/") else path


def _around(plan, sprint, session, task, root, config):
    """The names that the rules of the fields give to their functions, for one typed task."""
    import scaffold_plan as sp
    root = Path(os.path.abspath(root))
    return {"config": config, "plan": plan, "sprint": sprint, "session": session, "task": task, "folder": None, "measured": {},
            "site": sp.Site(root, sp._plan_folder(plan, config), [])}


def _config_of(config, root):
    from scaffold_plan import _found_config
    return _found_config(root) if config is None else config


def _body(file):
    """The lines of a rule file without its frontmatter and without empty lines around them, or None when nobody can read it."""
    from plan_part_rules import text_lines
    lines = text_lines(file) if file.is_file() else None
    if lines is None:
        return None
    parts = split_frontmatter_block("\n".join(lines) + "\n")
    lines = (parts[1] if parts else "\n".join(lines)).strip("\n").split("\n")
    return [line.rstrip() for line in lines]


def _titles(lines):
    from plan_change_rules import _headings
    return _headings(lines, fenced_lines(lines))


def _slug(words):
    return re.sub(r"[^\w\- ]", "", words.lower()).replace(" ", "-")


def _heading_behind(text, lines):
    """The heading line that a text names directly behind the path of a file, such as `#Line Ends`, `#line-ends` or ` ## Line Ends`, or ""."""
    mark = re.match(r"[`\"']?\s*(#{1,6})\s*(?=\S)", text)
    if not mark or not lines:
        return ""
    said = " ".join(text[mark.end():].split("\n")[0].replace("`", "").replace("*", "").split())
    anchor = re.match(r"[\w-]*", said)[0].lower()
    hits = [(len(words), -line, level, words) for line, level, words in _titles(lines) if words and (
        re.match(rf"{re.escape(' '.join(words.split()))}(?!\w)", said, re.IGNORECASE) or _slug(words) == anchor)]
    return f"{'#' * max(hits)[2]} {max(hits)[3]}" if hits else ""


def _span(heading, lines):
    """(first index, last index + 1) of the section below a heading line, or of the whole file."""
    titles = _titles(lines)
    at = next(((line, level) for line, level, words in titles if f"{'#' * level} {words}" == heading), None)
    if at is None:
        return 0, len(lines)
    return at[0], next((line for line, level, _words in titles if line > at[0] and level <= at[1]), len(lines))


def _outputs(up):
    """(output, path) for each file and folder that the task writes."""
    import scaffold_plan as sp
    from plan_fields import _plain
    return [(out, _plain(path, up)) for out in sp._rows(up["task"], "outputs") if sp._is_text(out.get("path")) for path in (out["path"], *sp._split_paths(out))]


def _of_config(config):
    """[(path, what stands behind it)] of each rule in `repos`."""
    from scaffold_plan import _rows
    return {id(entry): [(rule.partition("#")[0].strip(), rule[len(rule.partition("#")[0]):]) for rule in _texts(entry.get("rules"))] for entry in _rows(config or {}, "repos")}


def _texts(value):
    return [text for text in value if isinstance(text, str) and text.partition("#")[0].strip()] if isinstance(value, list) else []


def _named_in(text, paths):
    """[(path, what stands behind it)] of each rule file that a text names."""
    names = "|".join(re.escape(path).replace("/", r"[/\\]+") for path in sorted(paths, key=len, reverse=True))
    spots = {m.end(): m[0] for m in RULE_FILE_RE.finditer(text)}
    if names:
        spots.update({m.end(): m[0] for m in re.finditer(rf"(?<![\w.~:{{}}*<>/\\-])(?:\./)?(?:{names})(?![\w/\\]|\.\w)", text)})
    return [(path, text[end:]) for end, path in sorted(spots.items())]


def task_rules(plan, sprint, session, task, root, config=None, texts=()):
    """The rules that bind the files of a typed task, each place of a file once, as `Rule(path, heading)`."""
    import scaffold_plan as sp
    from plan_fields import _plain
    from plan_price_rules import _files_below
    from scoped_rules import match_destinations
    config = _config_of(config, root)
    up = _around(plan, sprint, session, task, root, config)
    root, listed, named, written = up["site"].root, _of_config(config), [], []
    for out, path in _outputs(up):
        key, endings = sp._file_key(path, up), tuple(sp._spec_strings(out.get("endings")))
        found = sp._repo_of(path, up)
        named += listed.get(id(found[1]), []) if found else []
        folder = endings or path.endswith(("/", "\\")) or (root / key).is_dir()
        written += _files_below(key, endings, up, root, config) if folder else [key]
    named += [(rule, "") for _name, rules in match_destinations(list(dict.fromkeys(written)), root) for rule in rules]
    said = [step.get(key) for step in sp._rows(task, "steps") for key in ("text", "if_fails")] + [row.get("text") for row in sp._rows(task, "criteria")]
    paths = {path for rules in listed.values() for path, _rest in rules}
    for text in (*said, *texts):
        if sp._is_text(text):
            named += _named_in(_plain(text, up), paths)
    made, places, bodies = {sp._file_key(path, up) for out, path in _outputs(up) if out.get("action") == "create"}, {}, {}
    for path, rest in named:
        key = sp._file_key(path, up)
        if key not in bodies:
            bodies[key] = _body(root / key)
        if bodies[key] is not None or key not in made:
            places.setdefault(key, {})[_heading_behind(rest, bodies[key])] = None
    rules = []
    for key, headings in places.items():
        spans = {heading: _span(heading, bodies[key] or []) for heading in headings}
        # A section inside of another named place stands there already.
        rules += [Rule(from_home(key), heading) for heading, (first, last) in spans.items() if not any(
            other != heading and start <= first and last <= end and ((start, end) != (first, last) or not other) for other, (start, end) in spans.items())]
    return rules


# The fields of a task that hold sentences. A command, a path and an id are none.
SENTENCES = {"text", "title", "if_fails", "if_absent", "for", "why", "statement", "reason", "answer", "default", "method", "then", "new", "given", "result",
             "defect", "keeps", "leaves", "unverified", "static_because"}


def _sentences(node):
    if isinstance(node, list):
        return [text for value in node for text in _sentences(value)]
    if not isinstance(node, dict):
        return []
    found = []
    for key, value in node.items():
        found += [text for text in (value if isinstance(value, list) else [value]) if key in SENTENCES and isinstance(text, str)]
        found += _sentences(value)
    return found


def item_sentences(item):
    """The sentences of an item, as the plan types them. Without a statement the quote of the source speaks for it."""
    from plan_source_rules import _quote_of
    source = item.get("source")
    quote = _quote_of(source) if isinstance(source, dict) and not str(item.get("statement") or "").strip() else ""
    return [*_sentences(item), *([quote] if isinstance(quote, str) and quote else [])]


def _is_for(item, up):
    """An entry of `tasks` of an item names the task, by its id or by a folder that the task writes into."""
    import scaffold_plan as sp
    from plan_fields import _plain
    full = sp._numbered_id(up, up["task"])
    ids = {full, full.removeprefix(f"{up['plan'].get('abbrev')}-"), full.replace("-META-", "-")}
    for entry in map(str.strip, sp._spec_strings(item.get("tasks"))):
        folder = re.fullmatch(r"writes:\s*(\S.*)", entry, re.DOTALL)
        if entry in ids:
            return True
        if folder and ((key := sp._file_key(_plain(folder[1], up), up)) == "." or any(sp._below(sp._file_key(path, up), key) is not None for _out, path in _outputs(up))):
            return True
    return False


def task_items(plan, sprint, session, task, root, config=None, texts=()):
    """The items that the file of a typed task must hold beside those that its steps print, in the order of `items`."""
    import scaffold_plan as sp
    from plan_cover_rules import _covers
    up = _around(plan, sprint, session, task, root, _config_of(config, root))
    own = "-".join(sp._numbered_id(up, task).split("-")[-3:-1])  # as in `S01-02`, in front of the id of an item of the session
    items = {str(row["id"]).strip(): row for row in sp._rows(plan, "items") if sp._is_text(row.get("id"))}
    taken = {str(row.get("id")).strip() for key in ("criteria", "claims") for row in sp._rows(task, key)}
    spelled = {short: name for name in items for short in (name, name.removeprefix(f"{own}.")) if short not in taken}
    if not spelled:
        return []
    named = re.compile(rf"(?<![\w.-])(?:{'|'.join(re.escape(short) for short in sorted(spelled, key=len, reverse=True))})(?![\w-]|\.\w)")
    shown = {name for step in sp._rows(task, "steps") for name in _covers(step)}
    found = {name for name, item in items.items() if item.get("kind") == "flag" and _is_for(item, up)}
    waiting = [*_sentences(task), *filter(sp._is_text, texts), *(text for name in sorted(shown | found) if name in items for text in item_sentences(items[name]))]
    while waiting:
        fresh = {spelled[m[0]] for m in named.finditer(waiting.pop())} - found - shown
        found |= fresh
        waiting += [text for name in fresh for text in item_sentences(items[name])]
    return [item for name, item in items.items() if name in found - shown]


def item_lines(items, plan, root):
    """The lines for the items of `task_items`, or none."""
    return ["**Items of the plan that this task names, or that a flag brings to it:**", "", *(
        f"- {item['id']} ({item.get('kind')}): {item_text(item['id'], plan, root)}" for item in items)] if items else []


def _gone(up):
    """The old path of each moved output, and the path of each deleted one."""
    import scaffold_plan as sp
    from plan_fields import _plain
    keys = {"move": "moved_from", "delete": "path"}
    return [_plain(out[key], up) for out in sp._rows(up["task"], "outputs") for key in [keys.get(str(out.get("action")))] if key and sp._is_text(out.get(key))]


def _by_repository(paths, up):
    """{repository: {path in it}} for each path in another repository than the project."""
    import scaffold_plan as sp
    from plan_fields import _from_root, repository_of
    root, found = up["site"].root, {}
    for path in paths:
        full = root / os.path.expanduser(sp._file_key(path, up))
        if sp._outside(path, up) and (repository := repository_of(full)):
            found.setdefault(_from_root(repository, root), {})[_from_root(full, repository)] = None
    return found


def other_repositories(plan, sprint, session, task, root, config=None):
    """{repository: [output]} for each output of a typed task that lies in another repository than the project.

    A repository that only loses a file to a move has an empty list.
    """
    up = _around(plan, sprint, session, task, root, _config_of(config, root))
    written = _by_repository([path for _out, path in _outputs(up)], up)
    return {repository: list(written.get(repository, ())) for repository in (*written, *(name for name in _by_repository(_gone(up), up) if name not in written))}


# ---------------------------------------------------------------- the pair

def _pasted(rule, root, written):
    """The lines for one rule: its path, and its text as a quote."""
    file = root / os.path.expanduser(rule.path)
    lines = _body(file)
    head = f"**Rule:** {code(rule.path)}{f' {rule.heading}' if rule.heading else ''}"
    if lines is None:
        return [f"{head} is not on the disk at the build. Read it in full before the first edit, and stop when it is still absent."]
    first, last = _span(rule.heading, lines) if rule.heading else (0, len(lines))
    lines = _relinked(lines, file, written)
    while last > first and not lines[last - 1]:
        last -= 1
    return [head, "", *(f"> {line}" if line else ">" for line in lines[first:last])]


def t_rules(lines, i, env):
    """Each rule that binds a file of the task, and what holds for its outputs in another repository."""
    if env.version == 1:
        return None
    around = env.typed_plan, env.typed_sprint, env.typed_session, env.typed_task, env.project_root, env.config
    body = body_of(env)
    texts = [*body["fills"].values(), *body["sections"].values()]
    rules, repositories, items = task_rules(*around, texts), other_repositories(*around), task_items(*around, texts)
    if not rules and not repositories and not items:
        return None
    _inner, count = read_pair(lines, i)
    consume(env, lines, i, count, "derived")
    # The plan folder may stand there without the links of its path, and both must start at one place.
    root, out = Path(os.path.realpath(env.project_root)), []
    written = Path(os.path.realpath(env.plan_dir or root)) / session_dir(env.sprint, env.session) / env.self_name
    if items:
        out += ["", *item_lines(items, env.typed_plan, env.project_root)]
    for rule in rules:
        out += ["", *_pasted(rule, root, written)]
    up = _around(*around[:5], _config_of(env.config, env.project_root))
    gone = _by_repository(_gone(up), up)
    for repository, outputs in repositories.items():
        # `git add` refuses a path that a `git mv` or a `git rm` has staged already. The commit takes such a path in each case.
        left = gone.get(repository, {})
        added, paths = (" ".join(map(shlex.quote, names)) for names in ([path for path in outputs if path not in left], dict.fromkeys((*outputs, *left))))
        said = {"repo": repository, "quoted": shlex.quote(repository), "paths": paths}
        said["adding"] = f"`git -C {said['quoted']} add -- {added}` and then " if added else ""
        said["which"] = "both commands" if added else "the command"
        out += ["", *(f"- {line.format(**said)}" for line in REPOSITORY_LINES)]
    return [lines[i], *out[1:], lines[i + count - 1]], count


# The handlers of version 2, each with the opening comment of its pair.
TASK_RULES = [H(r"<!-- from: rules -->", t_rules)]
