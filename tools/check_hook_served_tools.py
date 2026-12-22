"""Check that every hook-served tool is pinned by its node test and live-called.

A hooks module serves a tool by registering it with `$.tool.register(`. Two
things keep such a tool honest, and this check finds a tool that lacks either:

- its node test asserts that the tool call returns a string result. The host
  accepts a string, an array or nothing as a plugin tool's result and refuses
  an object, and both shipped tools return text;
- a reviewed LIVE_CALLS entry records one live call of the tool on a real
  build, or says why none exists yet.

The check reads text only. It walks every `*.ts` and `*.tsx` file under
`plugins/planwise/hooks/`, subfolders included, and imports or runs no node
code. It strips `//` and `/* */` comments before it matches anything, so a
commented-out call or assertion counts for nothing.

Each LIVE_CALLS entry is keyed by the tool's full name and names the
registering module, relative to `hooks/`. It carries exactly one evidence form:

- `build`, `date` and `grade`: the one live call, whose grade must be `pass`;
- `unproven`: the reason no live call is recorded yet.

Coverage is counted per tool, not per module:

- a module's tool registrations are its `registerTool({` and
  `$.tool.register({` calls, and at least one when it calls
  `$.tool.register(` through a wrapper. It needs one entry per registration;
- every full tool name `mcp__planwise__<name>` in the hook code needs an entry;
- an entry's tool name must appear in its own module, or in a file that
  module imports by a relative path. An entry whose module registers nothing,
  or whose name appears in neither, is stale.

The node test of `hooks/<a>/<b>.ts` is `tests/hooks/<a>-<b>.test.ts`; a module
at the top of `hooks/` maps to `tests/hooks/<stem>.test.ts`.

Known blind spots: the assertion pattern misses the reversed order
`'string' === typeof x.result`, and it counts a negated form such as
`assert.notEqual(typeof x.result, 'string')` as an assertion. A loop that
registers several specs from one call site counts as one registration. The
comment stripper does not parse regular-expression literals.

Exit codes: 0 clean, 1 a finding, 2 a blind walk (the hooks folder is missing,
holds no file, or holds no register call). One line per finding is printed,
then the summary line `walked {n} hook files; {m} register calls; {k} findings`.

Run from the plugin repo root:  python -B tools/check_hook_served_tools.py
"""

from __future__ import annotations

import argparse
import posixpath
import re
import sys
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path

DEFAULT_ROOT = Path(__file__).resolve().parent.parent
HOOKS_REL = Path("plugins") / "planwise" / "hooks"
TESTS_REL = Path("tests") / "hooks"
SUFFIXES = (".ts", ".tsx")
REGISTER_CALL = "$.tool.register("
SPEC_CALL = re.compile(r"(?:\bregisterTool|\$\.tool\.register)\(\s*\{")
FULL_NAME = re.compile(r"(?<![\w$])mcp__planwise__\w+")
STRING_RESULT = re.compile(r"""typeof\s+(?:[\w$]+\.)*result\s*(?:===?|,)\s*['"]string['"]""")
RELATIVE_IMPORT = re.compile(r"""\bfrom\s+['"](\.{1,2}/[^'"]+)['"]""")
# A string or template literal is kept whole, so a `//` inside it is not a comment.
COMMENT_OR_STRING = re.compile(
    r"""("(?:\\.|[^"\\\n])*"|'(?:\\.|[^'\\\n])*'|`(?:\\.|[^`\\])*`)|//[^\n]*|/\*.*?\*/""",
    re.DOTALL,
)
LIVE_FIELDS = ("build", "date", "grade")

# One entry per registered tool. A live call's build and date come from the
# run record of that call; record plain data only, never a plan or run name.
LIVE_CALLS: dict[str, dict[str, str]] = {
    "mcp__planwise__build_plan": {
        "module": "build-plan.ts",
        "build": "2.1.319",
        "date": "2026-11-08",
        "grade": "pass",
    },
    "mcp__planwise__draft_feedback": {
        "module": "draft-feedback.ts",
        "build": "2.1.300",
        "date": "2026-10-14",
        "grade": "pass",
    },
}


@dataclass
class Result:
    walked: int = 0
    registers: int = 0
    findings: list[str] = field(default_factory=list)
    blind: str | None = None


def strip_comments(text: str) -> str:
    return COMMENT_OR_STRING.sub(lambda m: m.group(1) if m.group(1) is not None else "", text)


def node_test_for(module: str) -> Path:
    """The node test of a module given relative to hooks/, such as feedback/live.ts."""
    stem = module.rsplit(".", 1)[0]
    return TESTS_REL / (stem.replace("/", "-") + ".test.ts")


def imported(module: str, code: str, known: set[str]) -> set[str]:
    """The hook files a module imports by a relative path, relative to hooks/."""
    found = set()
    for spec in RELATIVE_IMPORT.findall(code):
        target = posixpath.normpath(posixpath.join(posixpath.dirname(module), spec))
        for candidate in (target, *(target + suffix for suffix in SUFFIXES)):
            if candidate in known:
                found.add(candidate)
                break
    return found


def evidence_problem(tool: str, entry: dict[str, str]) -> str | None:
    live = [key for key in LIVE_FIELDS if key in entry]
    if (len(live) == len(LIVE_FIELDS)) == ("unproven" in entry) or 0 < len(live) < len(LIVE_FIELDS):
        return f"{tool}: the entry needs exactly one evidence form (build, date and grade; or unproven)"
    if live and entry["grade"] != "pass":
        return f"{tool}: the live call's grade is {entry['grade']!r}, not 'pass'"
    return None


def check(root: Path, live_calls: dict[str, dict[str, str]]) -> Result:
    result = Result()
    hooks = root / HOOKS_REL
    if not hooks.is_dir():
        result.blind = f"blind walk: {hooks.as_posix()} is not a folder"
        return result
    code = {
        path.relative_to(hooks).as_posix(): strip_comments(path.read_text(encoding="utf-8", errors="replace"))
        for path in sorted(hooks.rglob("*"))
        if path.is_file() and path.suffix in SUFFIXES
    }
    result.walked = len(code)
    result.registers = sum(text.count(REGISTER_CALL) for text in code.values())
    if result.walked == 0:
        result.blind = f"blind walk: {hooks.as_posix()} holds no .ts or .tsx file"
        return result
    if result.registers == 0:
        result.blind = f"blind walk: no {REGISTER_CALL} call in {result.walked} hook files"
        return result

    registrations = {
        rel: max(1, len(SPEC_CALL.findall(text))) for rel, text in code.items() if REGISTER_CALL in text
    }
    known = set(code)

    live_entries: Counter[str] = Counter()
    for tool, entry in sorted(live_calls.items()):
        module = entry.get("module", "")
        if module not in registrations:
            result.findings.append(f"{tool}: stale entry, hooks/{module} holds no {REGISTER_CALL} call")
            continue
        literal = re.compile(r"(?<![\w$])" + re.escape(tool) + r"(?![\w$])")
        searched = {module} | imported(module, code[module], known)
        if not any(literal.search(code[rel]) for rel in searched):
            result.findings.append(f"{tool}: stale entry, the tool name appears neither in hooks/{module} nor in a file it imports")
            continue
        live_entries[module] += 1
        problem = evidence_problem(tool, entry)
        if problem is not None:
            result.findings.append(problem)
            continue
        test = node_test_for(module)
        test_file = root / test
        if not test_file.is_file():
            result.findings.append(f"{tool}: the node test {test.as_posix()} is missing")
            continue
        test_code = strip_comments(test_file.read_text(encoding="utf-8", errors="replace"))
        if not STRING_RESULT.search(test_code):
            result.findings.append(f"{tool}: {test.as_posix()} asserts no string result (typeof ... result, 'string')")

    for rel, count in sorted(registrations.items()):
        entries = live_entries[rel]
        if entries == 0:
            result.findings.append(f"hooks/{rel}: registers a tool but no LIVE_CALLS entry names the module")
        elif entries != count:
            result.findings.append(f"hooks/{rel}: {count} tool registrations but {entries} LIVE_CALLS entries")

    named_tools = sorted({name for text in code.values() for name in FULL_NAME.findall(text)} - set(live_calls))
    for name in named_tools:
        result.findings.append(f"{name}: the hook code names this tool but no LIVE_CALLS entry is keyed by it")
    return result


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Check that every hook-served tool is pinned by its node test and live-called.")
    parser.add_argument("--root", type=Path, default=DEFAULT_ROOT, help="the plugin repo root (default: this repo)")
    args = parser.parse_args(argv)
    result = check(args.root, LIVE_CALLS)
    if result.blind is not None:
        print(result.blind)
        return 2
    for line in result.findings:
        print(line)
    print(f"walked {result.walked} hook files; {result.registers} register calls; {len(result.findings)} findings")
    return 1 if result.findings else 0


if __name__ == "__main__":
    sys.exit(main())
