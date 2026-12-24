#!/usr/bin/env python3
"""Frontmatter pins for every shipped agent file.

Predicate. Each `agents/*.md` file has `name` equal to its filename stem in
lowercase-hyphen form (at most 64 characters) and a `description` of at most
1024 characters. The "Shipped Effort Levels" table of the agent-authoring
reference and the agent files agree in both directions: every agent file is
named in the table, every table row matches the file's `effort`, and an agent
the table lists as inherited sets no `effort`. Every `model`, `effort` and
`permissionMode` value comes from the set the reference's quick-reference table
lists, and a YAML boolean is lowercase. No agent names a tool in both its
`tools` list and its `disallowedTools` list. The task-runner has no `tools`
list, its `disallowedTools` list holds every name of `RUNNER_DENIED_TOOLS`, and
it denies no name of `RUNNER_BUILTIN_TOOLS` and no `mcp__` name.

Input. The real agents folder and `references/agent-authoring.md`. The table
and the value sets are parsed from the reference at run time, never copied
into this file. The two task-runner tool sets are typed in this file and are
never read from the agent file.

The tool names are compared without their specifiers and in every list form:
a comma list, a YAML block list, a flow list and a quoted value.

Cannot see. The meaning of a pinned level (the table's Basis column), the
agent body, and any key the reference does not list. It reads no plan and no
agent outside the plugin. It does not see a built-in tool that a later CLI build
adds, so re-read `RUNNER_DENIED_TOOLS` against the tool list of a new build.

Reference sections pinned. `agent-authoring.md §2` (Required Fields,
Shipped Effort Levels, Validation Notes) and `agent-authoring.md §2b` (Common
Configuration Mistakes: a tool in both lists).

Controls. The live tree passes (positive). A renamed `name`, a removed table
row, a drifted `effort`, a stray `effort` on an inherited agent, a bad
`model`, an uppercase boolean, and a tool both granted and denied each fail
and name the item (mutation). So do a `tools` list on the task-runner, a name
missing from its deny-list and a needed or `mcp__` tool on that list. A
file with no frontmatter, and a reference with no table, fail loudly (parse).

Run with:  python -m pytest tests/test_agent_frontmatter.py -q
"""

import re
import shutil
import sys
import tempfile
import unittest
from pathlib import Path

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "plugins" / "planwise" / "scripts"))

from frontmatter_parser import (
    parse_frontmatter_map,
    split_frontmatter_block,
)
from markdown_parser import split_row_cells

PLUGIN = Path(__file__).resolve().parent.parent / "plugins" / "planwise"
AGENTS = PLUGIN / "agents"
REFERENCE = PLUGIN / "references" / "agent-authoring.md"

NAME_RE = re.compile(r"^[a-z0-9]+(-[a-z0-9]+)*$")
NAME_MAX = 64
DESCRIPTION_MAX = 1024
BACKTICK_TOKEN_RE = re.compile(r"`([^`]+)`")
BAD_BOOLEAN_RE = re.compile(r"^(True|TRUE|False|FALSE|Yes|YES|No|NO|On|ON|Off|OFF)$")
VALUE_FIELDS = ("model", "effort", "permissionMode")

# The task-runner carries no `tools` list, so it inherits the MCP tools of the
# session. Its deny-list alone narrows the built-in tools.
RUNNER_DENIED_TOOLS = frozenset({
    "Agent", "Artifact", "ArtifactCheck", "ArtifactComments", "ArtifactData",
    "CronCreate", "CronDelete", "CronList", "DesignSync", "EnterWorktree",
    "ExitWorktree", "LSP", "ListAgents", "ListConnectors", "ListPlugins",
    "ListSkills", "McpEvents", "Monitor", "PowerShell", "PushNotification",
    "REPL", "RemoteTrigger", "ReportFindings", "SavePlugin",
    "SearchMcpRegistry", "SearchPlugins", "SearchSkills", "SendFeedback",
    "SendToProject", "SendToProjectContext", "SendUserFile",
    "ShareOnboardingGuide", "Skill", "SuggestConnectors",
    "SuggestPluginInstall", "SuggestSkills", "TaskCreate", "TaskGet",
    "TaskList", "TaskOutput", "TaskStop", "TaskUpdate", "TeamCreate",
    "TeamDelete", "TodoWrite",
})
RUNNER_BUILTIN_TOOLS = frozenset({
    "Read", "Write", "Edit", "Glob", "Grep", "Bash", "SendMessage",
    "ToolSearch", "NotebookEdit", "WebFetch", "WebSearch",
})


def _unquote(value: str) -> str:
    value = value.strip()
    if len(value) >= 2 and value[0] == value[-1] and value[0] in "\"'":
        return value[1:-1]
    return value


def load_agents(agents_dir: Path) -> dict:
    """Return {stem: {key: value-text}} for every `*.md` in `agents_dir`.

    A file with no complete frontmatter block raises AssertionError, so a parse
    failure is loud and never an empty pass.
    """
    agents = {}
    for path in sorted(agents_dir.glob("*.md")):
        block = split_frontmatter_block(path.read_text(encoding="utf-8"))
        assert block is not None, f"{path.name} has no complete frontmatter block"
        fields = parse_frontmatter_map(block[0])
        assert fields is not None, f"{path.name} frontmatter cannot be attributed to keys"
        agents[path.stem] = fields
    assert agents, f"no agent files found under {agents_dir}"
    return agents


def description_text(value: str) -> str:
    """Return the logical description: a folded or literal block joined by spaces.

    The flat frontmatter map appends every line after the key to its value,
    including full-line YAML comments that follow the block, so those are dropped.
    """
    lines = [line for line in value.split("\n") if not line.lstrip().startswith("#")]
    if lines[0].strip() in (">", "|", ">-", "|-", ">+", "|+"):
        return " ".join(line.strip() for line in lines[1:] if line.strip())
    return _unquote(" ".join(line.strip() for line in lines))


def check_identity(agents: dict) -> list:
    """Return findings for name and description limits (one per defect)."""
    findings = []
    for stem, fields in agents.items():
        name = _unquote(fields.get("name", ""))
        if name != stem:
            findings.append(f"{stem}: name `{name}` differs from the filename stem")
        if not NAME_RE.match(name):
            findings.append(f"{stem}: name `{name}` is not lowercase-hyphen")
        if len(name) > NAME_MAX:
            findings.append(f"{stem}: name is {len(name)} characters, limit {NAME_MAX}")
        if "description" not in fields:
            findings.append(f"{stem}: description is missing")
        else:
            length = len(description_text(fields["description"]))
            if length > DESCRIPTION_MAX:
                findings.append(f"{stem}: description is {length} characters, limit {DESCRIPTION_MAX}")
    return findings


def _section_rows(reference_text: str, heading: str) -> list:
    """Return the cell lists of the data rows of the first table under `heading`."""
    lines = reference_text.splitlines()
    start = None
    for index, line in enumerate(lines):
        if re.match(r"^#{2,4}\s+" + re.escape(heading) + r"\s*$", line):
            start = index + 1
            break
    assert start is not None, f"heading `{heading}` not found in the reference"
    rows = []
    in_table = False
    for line in lines[start:]:
        if line.startswith("|"):
            in_table = True
            rows.append(split_row_cells(line))
        elif in_table or re.match(r"^#{1,4}\s", line):
            break
    assert len(rows) >= 3, f"no table rows under `{heading}`"
    return rows[2:]  # drop the header and the separator


def parse_effort_table(reference_text: str) -> tuple:
    """Return ({agent: effort} for pinned rows, {agent} for inherited rows)."""
    pinned = {}
    inherited = set()
    for cells in _section_rows(reference_text, "Shipped Effort Levels"):
        names = BACKTICK_TOKEN_RE.findall(cells[0])
        assert names, f"table row has no agent name: {cells[0]!r}"
        level_tokens = BACKTICK_TOKEN_RE.findall(cells[1])
        if level_tokens:
            assert len(names) == 1, f"a pinned row names one agent: {cells[0]!r}"
            pinned[names[0]] = level_tokens[0]
        else:
            assert "inherited" in cells[1], f"row for {names} is neither pinned nor inherited"
            inherited.update(names)
    assert pinned, "Shipped Effort Levels table lists no pinned agent"
    return pinned, inherited


def parse_value_sets(reference_text: str) -> dict:
    """Return {field: set of allowed values} from the Quick Reference table."""
    sets = {}
    for cells in _section_rows(reference_text, "Quick Reference"):
        field = BACKTICK_TOKEN_RE.findall(cells[0])
        if field and field[0] in VALUE_FIELDS:
            sets[field[0]] = set(BACKTICK_TOKEN_RE.findall(cells[4]))
    for field in VALUE_FIELDS:
        assert sets.get(field), f"Quick Reference lists no values for `{field}`"
    return sets


def check_effort_table(agents: dict, pinned: dict, inherited: set) -> list:
    """Return findings where the table and the agent files disagree, both directions."""
    findings = []
    for stem, fields in agents.items():
        effort = _unquote(fields["effort"]) if "effort" in fields else None
        if stem not in pinned and stem not in inherited:
            findings.append(f"{stem}: not named in the Shipped Effort Levels table")
        elif stem in pinned and effort != pinned[stem]:
            findings.append(f"{stem}: table pins `{pinned[stem]}`, file has {effort!r}")
        elif stem in inherited and effort is not None:
            findings.append(f"{stem}: table lists it as inherited, file sets effort `{effort}`")
    for name in sorted(set(pinned) | inherited):
        if name not in agents:
            findings.append(f"{name}: the table names an agent with no file")
    return findings


def check_values(agents: dict, value_sets: dict) -> list:
    """Return findings for out-of-set values and non-lowercase booleans."""
    findings = []
    for stem, fields in agents.items():
        for field in VALUE_FIELDS:
            if field in fields and _unquote(fields[field]) not in value_sets[field]:
                findings.append(f"{stem}: {field} `{_unquote(fields[field])}` is not in {sorted(value_sets[field])}")
        for key, value in fields.items():
            if "\n" not in value and BAD_BOOLEAN_RE.match(_unquote(value)):
                findings.append(f"{stem}: {key} `{value}` is a boolean that is not lowercase")
    return findings


SPECIFIER_RE = re.compile(r"\([^()\n]*\)")
YAML_COMMENT_RE = re.compile(r"(^|\s)#[^\n]*?(?=\r?$)", re.MULTILINE)
TOOL_NAME_RE = re.compile(r"[\w*][^\s,()\[\]\"']*")


def tool_set(value: str) -> set:
    """Return the tool names of a `tools` or `disallowedTools` value, without specifiers.

    It reads a comma list, a YAML block list, a flow list and a quoted value.
    The flat frontmatter map keeps YAML comments, so those are dropped. A
    specifier goes first, innermost parentheses first, because it can hold a
    comma, a space or a `#`.
    """
    previous = None
    while previous != value:
        previous, value = value, SPECIFIER_RE.sub("", value)
    return set(TOOL_NAME_RE.findall(YAML_COMMENT_RE.sub("", value)))


def check_tool_lists(agents: dict) -> list:
    """Return one finding per tool that an agent both grants and denies."""
    findings = []
    for stem, fields in agents.items():
        granted = tool_set(fields.get("tools", ""))
        denied = tool_set(fields.get("disallowedTools", ""))
        for tool in sorted(granted & denied):
            findings.append(f"{stem}: {tool} is in both tools and disallowedTools")
    return findings


def check_runner_reach(agents: dict) -> list:
    """Return findings where the task-runner's tool reach differs from the typed sets."""
    fields = agents["task-runner"]
    findings = []
    if "tools" in fields:
        findings.append("task-runner: has a `tools` list, which withholds every MCP tool it does not name")
    denied = tool_set(fields.get("disallowedTools", ""))
    for tool in sorted(RUNNER_DENIED_TOOLS - denied):
        findings.append(f"task-runner: {tool} is missing from disallowedTools")
    for tool in sorted(RUNNER_BUILTIN_TOOLS & denied):
        findings.append(f"task-runner: {tool} is in disallowedTools, and the runner needs it")
    for tool in sorted(name for name in denied if name.startswith("mcp__")):
        findings.append(f"task-runner: {tool} is in disallowedTools, and a task file may need it")
    return findings


def _live_findings() -> list:
    agents = load_agents(AGENTS)
    text = REFERENCE.read_text(encoding="utf-8")
    pinned, inherited = parse_effort_table(text)
    return (
        check_identity(agents)
        + check_effort_table(agents, pinned, inherited)
        + check_values(agents, parse_value_sets(text))
        + check_tool_lists(agents)
        + check_runner_reach(agents)
    )


class LiveTreeTests(unittest.TestCase):
    """Positive control: the real tree passes, and the checks saw a real tree."""

    def test_live_tree_has_no_findings(self):
        self.assertEqual(_live_findings(), [])

    def test_checks_saw_agents_and_the_table(self):
        agents = load_agents(AGENTS)
        pinned, inherited = parse_effort_table(REFERENCE.read_text(encoding="utf-8"))
        self.assertGreaterEqual(len(agents), 1)
        self.assertEqual(set(pinned) | inherited, set(agents))
        # an empty parse of both lists would let check_tool_lists pass on any tree
        both = [
            stem for stem, fields in agents.items()
            if tool_set(fields.get("tools", "")) and tool_set(fields.get("disallowedTools", ""))
        ]
        self.assertGreaterEqual(len(both), 1, "no agent has both a tools set and a disallowedTools set")

    def test_plan_preflight_is_pinned_high(self):
        pinned, _ = parse_effort_table(REFERENCE.read_text(encoding="utf-8"))
        self.assertEqual(pinned.get("plan-preflight"), "high")


class MutationControlTests(unittest.TestCase):
    """Each fixture adds one defect to a copy of the live tree."""

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.agents_dir = Path(self._tmp.name) / "agents"
        shutil.copytree(AGENTS, self.agents_dir)
        self.text = REFERENCE.read_text(encoding="utf-8")

    def _edit(self, stem: str, old: str, new: str) -> None:
        path = self.agents_dir / f"{stem}.md"
        content = path.read_text(encoding="utf-8")
        self.assertIn(old, content, f"fixture precondition: {stem} holds {old!r}")
        path.write_text(content.replace(old, new, 1), encoding="utf-8")

    def _all(self) -> list:
        agents = load_agents(self.agents_dir)
        pinned, inherited = parse_effort_table(self.text)
        return (
            check_identity(agents)
            + check_effort_table(agents, pinned, inherited)
            + check_values(agents, parse_value_sets(self.text))
            + check_tool_lists(agents)
            + check_runner_reach(agents)
        )

    def test_renamed_name_fails(self):
        # Breaks agent-authoring.md §2 Required Fields: `name` must match the filename.
        self._edit("plan-reviewer", "name: plan-reviewer", "name: planReviewer")
        findings = self._all()
        self.assertTrue(any(f.startswith("plan-reviewer:") and "name" in f for f in findings), findings)

    def test_removed_table_row_fails(self):
        # Breaks agent-authoring.md §2 Shipped Effort Levels: every agent file is named in the table.
        kept = [line for line in self.text.splitlines() if not line.startswith("| `plan-preflight` |")]
        self.assertLess(len(kept), len(self.text.splitlines()), "fixture precondition: the row exists")
        self.text = "\n".join(kept)
        findings = self._all()
        self.assertTrue(any(f.startswith("plan-preflight:") and "not named" in f for f in findings), findings)

    def test_drifted_effort_fails(self):
        # Breaks agent-authoring.md §2 Shipped Effort Levels: the file's effort equals the table's.
        self._edit("task-runner", "effort: medium", "effort: high")
        findings = self._all()
        self.assertTrue(any(f.startswith("task-runner:") and "table pins" in f for f in findings), findings)

    def test_effort_on_an_inherited_agent_fails(self):
        # Breaks agent-authoring.md §2 Shipped Effort Levels: an inherited agent sets no effort.
        self._edit("fix-agent", "model: sonnet", "model: sonnet\neffort: low")
        findings = self._all()
        self.assertTrue(any(f.startswith("fix-agent:") and "inherited" in f for f in findings), findings)

    def test_out_of_set_model_fails(self):
        # Breaks agent-authoring.md §2 Validation Notes: values come from the listed sets.
        self._edit("fix-agent", "model: sonnet", "model: gpt")
        findings = self._all()
        self.assertTrue(any(f.startswith("fix-agent:") and "model" in f for f in findings), findings)

    def test_uppercase_boolean_fails(self):
        # Breaks agent-authoring.md §2 Validation Notes: YAML booleans are lowercase.
        self._edit("fix-agent", "model: sonnet", "model: sonnet\nbackground: True")
        findings = self._all()
        self.assertTrue(any(f.startswith("fix-agent:") and "background" in f for f in findings), findings)

    def test_tool_granted_and_denied_fails(self):
        # Breaks agent-authoring.md §2b Common Configuration Mistakes: a tool is granted or denied, never both.
        self._edit("ei-extractor", "disallowedTools: NotebookEdit", "disallowedTools: Write, NotebookEdit")
        findings = self._all()
        self.assertTrue(any(f.startswith("ei-extractor:") and "Write" in f for f in findings), findings)

    def test_runner_with_a_tools_list_fails(self):
        # A `tools` list is an allow-list, so it withholds the MCP tools of the session.
        self._edit("task-runner", "model: inherit", "tools: Read\nmodel: inherit")
        self.assertEqual(
            self._all(),
            ["task-runner: has a `tools` list, which withholds every MCP tool it does not name"],
        )

    def test_runner_losing_a_denied_name_fails(self):
        # Without a `tools` list, a name that leaves the deny-list reaches the runner.
        self._edit("task-runner", ", TodoWrite", "")
        self.assertEqual(self._all(), ["task-runner: TodoWrite is missing from disallowedTools"])

    def test_runner_denying_an_mcp_tool_fails(self):
        # An `mcp__` entry withholds a server from the runner just as a `tools` list did.
        self._edit("task-runner", "disallowedTools: ", "disallowedTools: mcp__example, ")
        self.assertEqual(
            self._all(),
            ["task-runner: mcp__example is in disallowedTools, and a task file may need it"],
        )

    def test_runner_denying_a_needed_tool_fails(self):
        # A task file runs through the built-in tools, so none of them may be denied.
        self._edit("task-runner", "disallowedTools: ", "disallowedTools: Read, ")
        self.assertEqual(
            self._all(),
            ["task-runner: Read is in disallowedTools, and the runner needs it"],
        )

    def test_overlong_description_fails(self):
        # Breaks agent-authoring.md §2 Required Fields: description is at most 1024 characters.
        self._edit("fix-agent", "model: sonnet", "model: sonnet\ndescription: " + "x" * 1030)
        # a second description key replaces the first in the flat map
        findings = self._all()
        self.assertTrue(any(f.startswith("fix-agent:") and "description" in f for f in findings), findings)


class ToolListFormTests(unittest.TestCase):
    """The tool-list check reads every list form, through `load_agents`, the real reader."""

    def _findings(self, tools: str, denied: str) -> list:
        with tempfile.TemporaryDirectory() as tmp:
            text = f"---\nname: sample\ndescription: a sample\n{tools}\n{denied}\n---\nBody\n"
            (Path(tmp) / "sample.md").write_text(text, encoding="utf-8")
            return check_tool_lists(load_agents(Path(tmp)))

    def test_a_tool_in_both_lists_is_one_finding_in_every_form(self):
        cases = [
            ("two comma lists", "tools: Read, Edit", "disallowedTools: Write, Edit", "Edit"),
            ("two block lists", "tools:\n  - Read\n  - Edit", "disallowedTools:\n  - Edit", "Edit"),
            ("comma list, then block list", "tools: Read, Edit", "disallowedTools:\n  - Write\n  - Edit", "Edit"),
            ("block list, then comma list", "tools:\n  - Read\n  - Edit", "disallowedTools: Write, Edit", "Edit"),
            ("block list without indent", "tools:\n- Read\n- Edit", "disallowedTools:\n- Edit", "Edit"),
            ("flow list, name first", "tools: [Edit, Read]", "disallowedTools: Edit", "Edit"),
            ("flow list, name last", "tools: [Read, Edit]", "disallowedTools: Edit", "Edit"),
            ("flow list over two lines", "tools: [Read,\n  Edit]", "disallowedTools: Edit", "Edit"),
            ("double-quoted value, name first", 'tools: "Edit, Read"', "disallowedTools: Edit", "Edit"),
            ("double-quoted value, name last", 'tools: "Read, Edit"', "disallowedTools: Edit", "Edit"),
            ("single-quoted value, name last", "tools: 'Read, Edit'", "disallowedTools: Edit", "Edit"),
            ("quoted names in a flow list", 'tools: ["Read", "Edit"]', "disallowedTools: Edit", "Edit"),
            ("specifier granted, name denied", "tools: Read, Bash(git *)", "disallowedTools: Bash", "Bash"),
            ("name granted, specifier denied", "tools: Read, Bash", "disallowedTools: Bash(git push *)", "Bash"),
            ("two different specifiers", "tools: Bash(git *), Bash(npm *)", "disallowedTools: Bash(git push *)", "Bash"),
            ("comma in a specifier", "tools: Agent(one, two), Read", "disallowedTools: Agent", "Agent"),
            ("name before an end-of-line comment", "tools: Read, Edit # keep", "disallowedTools: Edit", "Edit"),
            (
                "name between two comment lines that share one pair of parentheses",
                "tools:\n  # ask (first\n  - Edit\n  # later)",
                "disallowedTools: Edit",
                "Edit",
            ),
        ]
        for label, tools, denied, tool in cases:
            with self.subTest(label):
                self.assertEqual(
                    self._findings(tools, denied),
                    [f"sample: {tool} is in both tools and disallowedTools"],
                )

    def test_two_disjoint_lists_give_no_finding(self):
        cases = [
            ("specifier granted, other names denied", "tools: Read, Bash(git *)", "disallowedTools: Write, Edit"),
            (
                "comment lines name a denied tool, with a parenthesis that closes on the next comment line",
                "tools:\n  - Read\n  # Write (maybe\n  # Write) never",
                "disallowedTools: Write",
            ),
            ("comment line in a block list", "tools:\n  - Read\n  # - Write\n  - Grep", "disallowedTools: Write"),
            ("end-of-line comment names a denied tool", "tools: Read # never Write", "disallowedTools: Write"),
            ("same words in two specifiers", "tools: Agent(one, two)", "disallowedTools: Skill(one, two)"),
            ("nested parentheses in a specifier", "tools: Bash(echo $(date) Write)", "disallowedTools: Write"),
            ("block lists that share only the dash", "tools:\n  - Read", "disallowedTools:\n  - Write"),
            ("folded values that share only the marker", "tools: >-\n  Read", "disallowedTools: >-\n  Write"),
            ("a name that starts with another name", "tools: TaskGet", "disallowedTools: Task"),
        ]
        for label, tools, denied in cases:
            with self.subTest(label):
                self.assertEqual(self._findings(tools, denied), [])


class ParseControlTests(unittest.TestCase):
    """A parse failure is loud, never an empty pass."""

    def test_agent_without_frontmatter_raises(self):
        with tempfile.TemporaryDirectory() as tmp:
            (Path(tmp) / "broken-agent.md").write_text("# no frontmatter here\n", encoding="utf-8")
            with self.assertRaises(AssertionError) as caught:
                load_agents(Path(tmp))
            self.assertIn("broken-agent.md", str(caught.exception))

    def test_empty_agents_folder_raises(self):
        with tempfile.TemporaryDirectory() as tmp, self.assertRaises(AssertionError):
            load_agents(Path(tmp))

    def test_reference_without_the_table_raises(self):
        with self.assertRaises(AssertionError):
            parse_effort_table("# Title\n\nno table here\n")


if __name__ == "__main__":
    unittest.main()
