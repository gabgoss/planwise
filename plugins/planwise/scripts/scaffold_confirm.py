#!/usr/bin/env python3
"""Print the Scaffolding Write Confirmation block of a plan scaffold.

Rules computed: handlers/plan-scaffolding.md Step 3.5 (the fan-out rule, the
per-agent fit and the scaffold units) and references/session-context-budget.md
§5 (the practical session limit).

Input: --config PATH, and --input PATH or "-" for standard input, read as UTF-8
and holding:

    {"plan": "<name (ABBREV)>", "next": "<first file to write>",
     "sprints": [{"id": "S01",
                  "primary": ["<source path>"], "reference": ["<source path>"],
                  "sessions": [{"id": "01", "tasks": 3}]}]}

A sprint's "primary" and "reference" lists are its source_map rows by scope. A
source two sprints list counts once in S_src and once in each sprint's figure.
Token figures are measure_files.py estimates. The start cost of an agent's window
comes from the config, and "assumed" stands behind it when nobody measured one.

Output: the block, one line per fact. AGENT_FIT and SCAFFOLD_UNITS lines print
on a fan-out pass only, which --force-fan-out also plans at or below the
threshold. A unit row names its sessions, its sprint files and its file count.
A sprint of at most 8 files is one unit. A larger one groups whole sessions in
order, at most 8 files a unit, and its Sprint Plan and Sprint Signoff form the
close unit. A session over 8 files is its own unit.

Exit: 0 printed; 2 on an unreadable or malformed config or input, or a source
that cannot be measured.

What it cannot see: a source the input leaves out, a part split an extractor
makes later (the file count holds one Execution Input per sprint), and whether
the block was shown to the person.
"""

from __future__ import annotations

import sys

sys.dont_write_bytecode = True

import argparse
import json
import os
from pathlib import Path

from config_loader import CONFIG_READ_ERRORS, get_window_overhead, load_config
from measure_files import measure_file

UNIT_CAP = 8


def practical_limit(window: int) -> int:
    return 400_000 if window >= 1_000_000 else 100_000


def units(sessions: list[tuple[str, int]], sprint_files: list[str]) -> list[tuple[str, str, int]]:
    """``(session ids, sprint files, file count)`` per scaffold unit of one sprint.
    A session counts its Orchestration, its Recovery file and its task files. A
    scaffolder fills only what its row names, so the sprint files are named."""
    sized = [(number, 2 + tasks) for number, tasks in sessions]
    names = ", ".join(sprint_files)
    total = sum(files for _number, files in sized) + len(sprint_files)
    if total <= UNIT_CAP:
        return [(", ".join(number for number, _files in sized), names, total)]
    groups: list[list] = []
    for number, files in sized:
        if groups and groups[-1][1] + files <= UNIT_CAP:
            groups[-1][0].append(number)
            groups[-1][1] += files
        else:
            groups.append([[number], files])
    return [(", ".join(numbers), "none", files) for numbers, files in groups] + [("close", names, len(sprint_files))]


def fit_verdict(sources: int, reference: int, limit: int, overhead: int) -> str:
    """``over`` when the reference rows alone reach the bound, so no split can help. ``overhead`` is the agent's own footprint."""
    if 2 * sources + overhead < limit:
        return "fits"
    return "over" if 2 * reference + overhead >= limit else "split"


def _read_plan(data: dict) -> tuple[str, str, list[dict]]:
    """The plan name, the next file and the sprints. Raises ``ValueError`` on a shape it cannot read."""
    sprints = []
    for sprint in data["sprints"]:
        sessions = [(str(s["id"]), int(s["tasks"])) for s in sprint["sessions"]]
        primary = [str(p) for p in sprint["primary"]]
        reference = [str(p) for p in sprint.get("reference", [])]
        if not sessions or not primary + reference:
            raise ValueError(f"sprint {sprint['id']} has no session or no source")
        sprints.append({"id": str(sprint["id"]), "sessions": sessions, "primary": primary, "reference": reference})
    if not sprints or len({s["id"] for s in sprints}) != len(sprints):
        raise ValueError("the sprints are empty or repeat an id")
    return str(data["plan"]), str(data["next"]), sprints


def block(plan: str, next_file: str, sprints: list[dict], limit: int, overhead: tuple[int, bool],
          forced: bool = False) -> list[str]:
    """The confirmation block. ``overhead`` is the start cost of an agent's window in tokens, and whether it was
    measured. Raises ``OSError`` for a source that cannot be measured."""
    sizes: dict[str, int] = {}

    def total(paths: list[str]) -> int:
        keys = {os.path.normcase(os.path.abspath(p)): p for p in paths}
        for key, path in keys.items():
            if key not in sizes:
                sizes[key] = measure_file(path)["tokens"]
        return sum(sizes[key] for key in keys)

    source_tokens = total([p for s in sprints for p in s["primary"] + s["reference"]])
    over = 2 * source_tokens > limit
    fan_out = over or forced
    signoffs = sum(len(s["sessions"]) > 1 for s in sprints)
    # Each sprint has an Execution Input, a Deferred / Out-of-Scope Log and a Sprint Plan.
    files = 1 + 3 * len(sprints) + signoffs + sum(2 + tasks for s in sprints for _n, tasks in s["sessions"])
    lines = [
        "CONTEXT LOADED",
        f"Plan: {plan}",
        f"Expected outputs: 1 Master Plan + {len(sprints)} Execution Inputs + {len(sprints)} Sprint Plans",
        "Per-sprint session count: " + ", ".join(f"{s['id']}: {len(s['sessions'])} sessions" for s in sprints),
        f"Total file count: {files} files",
        f"FAN_OUT: S_src={source_tokens} inline_estimate={2 * source_tokens} limit={limit} -> "
        + ("fan-out" if over else "fan-out (forced)" if forced else "inline"),
    ]
    if fan_out:
        own, measured = overhead
        for s in sprints:
            sources = total(s["primary"] + s["reference"])
            verdict = fit_verdict(sources, total(s["reference"]), limit, own)
            lines.append(f"AGENT_FIT: {s['id']} S_src={sources} estimate={2 * sources + own} "
                         f"(overhead {own}{'' if measured else ' assumed'}) limit={limit} -> {verdict}")
        for s in sprints:
            sprint_files = ["Sprint Plan"] + (["Sprint Signoff"] if len(s["sessions"]) > 1 else [])
            for k, (ids, names, count) in enumerate(units(s["sessions"], sprint_files), start=1):
                lines.append(f"SCAFFOLD_UNITS: {s['id']} U{k} | {ids} | {names} | {count} files")
    lines.append(f"Next Action: Write {next_file}")
    return lines


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Print the Scaffolding Write Confirmation block.")
    parser.add_argument("--config", required=True, type=Path, help="the project's config.yaml")
    parser.add_argument("--input", default="-", help='the decomposition JSON, or "-" for standard input')
    parser.add_argument("--force-fan-out", action="store_true",
                        help="plan the fan-out path at or below the threshold")
    args = parser.parse_args(argv)
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8")
    try:
        if not args.config.is_file():
            raise ValueError(f"--config names no file: {args.config}")
        config = load_config(config_path=args.config)
        context = config.get("context") or {}
        if not isinstance(context, dict):
            raise TypeError(f"--config holds no context mapping: {args.config}")
        window = int(context.get("context_window") or 200_000)
        # A pipe decodes as the console code page on Windows, so read the bytes.
        raw = (sys.stdin.buffer.read().decode("utf-8-sig") if args.input == "-"
               else Path(args.input).read_text(encoding="utf-8-sig"))
        lines = block(*_read_plan(json.loads(raw)), practical_limit(window), get_window_overhead(config),
                      args.force_fan_out)
    except (*CONFIG_READ_ERRORS, OverflowError) as exc:
        print(f"scaffold_confirm: {type(exc).__name__}: {exc}", file=sys.stderr)
        return 2
    print("\n".join(lines))
    return 0


if __name__ == "__main__":
    sys.exit(main())
