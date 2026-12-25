"""The release review at the closeout of `/planwise run`, and the requirements copy at its start.

The handler text is prose, so each test reads a command, a phrase or a rule from the shipped text and
runs it on the real scripts: `release_review.py`, `resolve_next_session.py`, `closeout_session.py`,
`auto_run.py` and the agent guard. No test proves that a model follows the text.
"""

import io
import json
import re
import shlex
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.dont_write_bytecode = True
PLUGIN = Path(__file__).resolve().parent.parent / "plugins" / "planwise"
sys.path.insert(0, str(PLUGIN / "scripts"))

import auto_run
import release_review as rr
import test_auto_run as auto_fixture
import test_closeout_session as closeout_fixture
import test_release_review as review_fixture
import test_resolve_next_session as resolver_fixture
from context_calibration import derive_structural_floor
from node_runtime import usable_node
from scaffold_plan import DEFAULT_TEMPLATES, render_all
from test_plan_build import make_spec

SOURCE = "planwise/Plans/Sample/ABC-S01-02-Orchestration.md ABC-S01-02"
FINISHED = b"# Release Review\n\n**Counts:** DONE 0, PARTIAL 0, MISSING 4, N/A 0 (4 requirements)\n"
QUESTION = b"\nShould the old format stay?\nNo, drop it.\n"


def shipped(name):
    return (PLUGIN / name).read_text(encoding="utf-8")


def part(text, heading):
    """The text below `heading`, with its subsections, up to the next heading of its level or above."""
    level = len(heading) - len(heading.lstrip("#"))
    found = re.findall(rf"(?ms)^{re.escape(heading)}[^\n]*\n(.*?)(?=^#{{1,{level}}} |\Z)", text)
    assert len(found) == 1, f"{heading}: {len(found)} hits"
    return found[0]


def run_step(heading):
    return part(shipped("handlers/run.md"), heading)


def reference(heading):
    return part(shipped("references/release-review.md"), heading)


def commands(text, name):
    """Each fenced bash line that holds `name`, as an argument list with its placeholders."""
    blocks = re.findall(r"(?ms)^ *```bash\n(.*?)^ *```$", text)
    return [shlex.split(line) for block in blocks for line in block.splitlines() if name in line]


def filled(argv, **values):
    """The arguments with each `{placeholder}` replaced. An underscore stands for a space."""
    for name, value in values.items():
        argv = [arg.replace("{" + name.replace("_", " ") + "}", str(value)) for arg in argv]
    return argv


def script_args(argv):
    """The arguments after the script, without `--config`, which the fixture project adds."""
    args = argv[next(i for i, arg in enumerate(argv) if arg.endswith("release_review.py")) + 1:]
    at = args.index("--config")
    return args[:at] + args[at + 2:]


def flags_in(text):
    return set(re.findall(r"(?<![\w-])--[a-z][a-z-]*[a-z]", text))


def help_flags(command):
    """(every flag, the required flags) of one command of release_review.py."""
    done = subprocess.run([sys.executable, "-B", str(PLUGIN / "scripts" / "release_review.py"), command, "--help"],
                          capture_output=True, text=True, encoding="utf-8", check=True)
    usage = done.stdout.split("\n\n", 1)[0]
    return flags_in(done.stdout), flags_in(re.sub(r"\[[^\]]*\]", "", usage))


def add_typed(project, data):
    with mock.patch.object(sys, "stdin", io.TextIOWrapper(io.BytesIO(data), encoding="utf-8")):
        return project.run("add-request", "--copy", project.requirements, "--request-file", "-")


def write_report(folder, rows=review_fixture.GOOD_ROWS):
    (folder / rr.REPORT_NAME).write_text(review_fixture.report(rows), encoding="utf-8")


class StepTextTest(unittest.TestCase):
    def test_order_of_the_steps(self):
        text = shipped("handlers/run.md")
        headings = ["### Step 4.2: ", "### Step 4.2.1: ", "### Step 4.2a: ", "### Step 4.3: "]
        places = []
        for heading in headings:
            with self.subTest(heading):
                self.assertEqual(text.count(f"\n{heading}"), 1)
                places.append(text.index(f"\n{heading}"))
        self.assertEqual(places, sorted(places))
        inside = sum(run_step(step).count("release_review.py") for step in ("### Step 1.4: ", "### Step 4.2.1: "))
        self.assertEqual((inside, text.count("release_review.py")), (2, 2))

    def test_first_start_stands_after_the_approval(self):
        text = shipped("handlers/run.md")
        places = [text.index(mark) for mark in ("\n### Step 1.3: ACT", "Only proceed after user approval", "\n### Step 1.4: ", "\n## Phase 2")]
        self.assertEqual(places, sorted(places))
        step = run_step("### Step 1.4: ")
        for phrase in ("before any status changes", "NOT_STARTED", "IN_PROGRESS"):
            with self.subTest(phrase):
                self.assertIn(phrase, step)
        (command,) = commands(step, "release_review.py")
        known, required = help_flags("add-repo")
        self.assertIn("add-repo", command)
        self.assertLessEqual(flags_in(" ".join(command)), known)
        self.assertLessEqual(required, flags_in(" ".join(command)))

    def test_review_is_read_on_demand(self):
        step = run_step("### Step 4.2.1: ")
        for phrase in ("references/release-review.md", "NEXT: none", "Unfinished earlier:", "skipped: {reason}"):
            with self.subTest(phrase):
                self.assertIn(phrase, step)
        always = derive_structural_floor(PLUGIN)["subcommands"]["run"]["always_load"]
        self.assertIn("session-execution-protocol.md", always)
        self.assertNotIn("release-review.md", always)

    def test_later_answers_share_one_rule(self):
        places = {
            "run.md": run_step("### Step 1.4: "),
            "plan Part 3, Step 10": part(shipped("handlers/plan-Part-3-VerifyConfirmAndReview.md"), "### Step 10: "),
            "review.md": part(shipped("handlers/review.md"), "### Post-Report Actions"),
        }
        for name, text in places.items():
            with self.subTest(name):
                self.assertRegex(text, r'by item 4 of (the \[|")Requirements Capture Step')
        items = part(shipped("handlers/plan.md"), "#### Requirements Capture Step")
        self.assertIn("add-request", items[items.index("\n4. "):])

    def test_calls_of_the_procedure(self):
        procedure = reference("## Procedure")
        calls = commands(procedure, "release_review.py")
        self.assertEqual([script_args(call)[0] for call in calls], ["packet", "check"])
        # The codes of each command, by the item of the procedure that holds its call.
        codes = {"packet": ("2. ", "3. ", {0, 2, 3}), "check": ("4. ", "5. ", {0, 1, 2, 4})}
        for call in calls:
            command = script_args(call)[0]
            with self.subTest(command):
                known, required = help_flags(command)
                self.assertLessEqual(flags_in(" ".join(call)), known)
                self.assertLessEqual(required, flags_in(" ".join(call)))
                start, end, expected = codes[command]
                item = procedure[procedure.index(f"\n{start}"):procedure.index(f"\n{end}")]
                actions = dict(re.findall(r"(?m)^   - \*\*Exit (\d)[^*]*\*\* (\S[^\r\n]*)", item))
                self.assertEqual({int(code) for code in actions}, expected)

    def test_exit_4_lines_have_a_remedy(self):
        section = reference("## Exit 4 of the Check")
        table = section.split("\n### ", 1)[0]
        script = shipped("scripts/release_review.py")
        for phrase in ("is not the one that the packet holds, so build a new packet",
                       "cannot be used, so build a new packet",
                       "was built for another plan or for other requirements",
                       "so run check again on the same packet",
                       "is no skip record, so the review is not filed over it",
                       "could not write"):
            with self.subTest(phrase):
                self.assertIn(phrase, script)
                self.assertRegex(table, rf"(?m)^\| `{re.escape(phrase)}` \| \S")
        self.assertIn("One new packet per closeout", section)

    def test_review_changes_no_status(self):
        step = run_step("### Step 4.3: ")
        self.assertIn("--master-status", step)
        self.assertNotIn("release review", step.lower())
        for word in ("MISSING", "PARTIAL"):
            with self.subTest(word):
                self.assertNotIn(word, step)
        self.assertRegex(shipped("references/release-review.md"), r"(?m)^The review changes no status\.")

    def test_dispatch_names_the_reviewer_and_not_the_plan(self):
        section = reference("## The Reviewer's Prompt")
        correct = section[section.index("> CORRECT"):]
        self.assertIn('subagent_type: "planwise:release-reviewer"', correct)
        self.assertIn("run_in_background: false", correct)
        self.assertRegex(shipped("agents/release-reviewer.md"), r"(?m)^name: release-reviewer$")
        (prompt,) = re.findall(r"(?m)^>   prompt: ([^\r\n]*)", correct)
        self.assertIn("status block", prompt)
        rest = prompt.replace("status block", "").lower()
        for word in ("plan", "session", "{abbrev}", "status"):
            with self.subTest(word):
                self.assertNotIn(word, rest)

    def test_auto_run_text(self):
        (hook,) = [line for line in run_step("### Step 4.2.1: ").splitlines() if "run-Part-2-AutoRun.md" in line]
        self.assertTrue(hook.startswith("In an auto run"), hook)
        sites = part(shipped("handlers/run-Part-2-AutoRun.md"), "## Question and Stop Sites")
        for row in ("| Step 4.2.1 release review denied or failed | Candidate, then continue |",
                    '| Step 4.2.1 Release Review | "Filing" |'):
            with self.subTest(row):
                self.assertEqual(sites.splitlines().count(row), 1)
        rules = reference("## In an Auto Run")
        for phrase in ("Filing: done", "--free-slots", "release-review-not-run", "exit 4", "blocks-session:"):
            with self.subTest(phrase):
                self.assertIn(phrase, rules)
        self.assertNotIn("--stop --reason", rules)

    def test_template_holds_the_line_once(self):
        text = shipped("templates/summary-template.md")
        lines = [line for line in text.splitlines() if line.startswith("**Release review:**")]
        self.assertEqual(len(lines), 1)
        places = [text.index(mark) for mark in ("## Success Criteria Status", "| {criterion from Orchestration} | Met |",
                                                "\n**Release review:**", "\n## Context Notes")]
        self.assertEqual(places, sorted(places))
        for phrase in ("Plan's own count (closing session):", "skipped:"):
            with self.subTest(phrase):
                self.assertIn(phrase, lines[0])


class RequirementsCopyTest(review_fixture.ReviewCase):
    def started_plan(self):
        """A project whose plan of two sessions, as the plan build writes it, names the captured copy."""
        project = self.project()
        self.assertEqual(project.capture()[0], 0)
        project.set_master(None)
        folder = project.planwise / "Plans" / "Orchard" / "Execution"
        for name, text in render_all(make_spec(), DEFAULT_TEMPLATES)[0].items():
            path = folder / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(text, encoding="utf-8")
        self.assertEqual(len(list(folder.glob("*/*/*-Recovery.md"))), 2)
        master = folder / "QZX-Master-Plan.md"
        copy = "../../Sample/ABC-Requirements.md"
        self.replace(master, "\n**Requirements:** none", f"\n**Requirements:** {copy}")
        (call,) = commands(run_step("### Step 1.4: "), "release_review.py")
        return project, folder, master, script_args(filled(call, copy=(folder / copy).as_posix()))

    def replace(self, path, old, new):
        text = path.read_text(encoding="utf-8")
        self.assertIn(old, text)
        path.write_text(text.replace(old, new, 1), encoding="utf-8")

    def test_first_start_moves_the_bases_once(self):
        project, _folder, master, call = self.started_plan()
        status = "READY_TO_EXECUTE"
        for word in ("PLANNING", "READY_TO_EXECUTE", "REVIEWED", "APPROVED", "NEEDS_FIXES"):
            with self.subTest(word):
                self.replace(master, f"**Status:** {status}", f"**Status:** {word}")
                status = word
                old = project.git("rev-parse", "HEAD")
                project.write("src/before.py", f"{word}\n")
                project.commit()
                new = project.git("rev-parse", "HEAD")
                self.assertEqual(project.run(*call), (0, [f"moved: . {old} -> {new}"]))
                self.assertEqual(project.run(*call), (0, ["nothing was missing"]))

    def test_a_started_plan_keeps_its_bases(self):
        project, folder, master, call = self.started_plan()
        project.write("src/before.py", "work\n")
        project.commit()
        recovery, orchestration = (min(folder.glob(f"*/*/*-{name}.md")) for name in ("Recovery", "Orchestration"))
        before = project.requirements.read_bytes()
        for path, old, new in (
                (recovery, "**Session Status:** NOT_STARTED", "**Session Status:** IN_PROGRESS"),
                (master, "| \u23f3 NOT STARTED | - | - |", "| \u2705 COMPLETE | - | - |"),
                (orchestration, "**Status:** PLANNED", "**Status:** IN_PROGRESS")):
            with self.subTest(path.name):
                clean = path.read_bytes()
                self.replace(path, old, new)
                code, lines = project.run(*call)
                self.assertEqual(code, 1, lines)
                self.assertIn("has started", lines[0])
                self.assertEqual(project.requirements.read_bytes(), before)
                path.write_bytes(clean)
        self.assertEqual(project.run(*call)[0], 0)  # the control: the same plan, not started

    def test_a_later_answer_stands_last(self):
        project = self.project().ready()
        self.assertEqual(add_typed(project, QUESTION), (0, ["added: request typed request"]))
        self.assertTrue(project.requirements.read_bytes().endswith(QUESTION))
        folder = project.packed()
        items = (folder / "items.txt").read_text(encoding="utf-8").splitlines()
        self.assertEqual(items[-1], "5. Should the old format stay? No, drop it.")

    def test_an_answer_after_the_packet_outdates_it(self):
        project = self.project().ready()
        folder = project.packed()
        write_report(folder)
        self.assertEqual(add_typed(project, QUESTION)[0], 0)
        code, lines = project.check(folder)
        self.assertEqual(code, 4, lines)
        self.assertIn("for other requirements", lines[0])

    def test_no_answer_is_added_beside_a_finished_review(self):
        project = self.project().ready()
        project.review.write_bytes(FINISHED)
        before = project.requirements.read_bytes()
        code, lines = add_typed(project, QUESTION)
        self.assertEqual(code, 1, lines)
        self.assertIn("holds a finished review", lines[0])
        self.assertEqual(project.requirements.read_bytes(), before)


class ProcedureTest(review_fixture.ReviewCase):
    def calls(self, project, folder=""):
        """The two calls of the procedure, with their placeholders filled for one project."""
        return [script_args(filled(call, plan_folder=project.plan.as_posix(), packet_folder=Path(folder).as_posix()))
                for call in commands(reference("## Procedure"), "release_review.py")]

    def test_plan_without_requirements_is_skipped(self):
        project = self.project()
        project.set_master("none")
        code, lines = project.run(*self.calls(project)[0])
        self.assertEqual(code, 3, lines)
        self.assertTrue(any(line.startswith("skipped: ") for line in lines), lines)

    def test_the_change_is_compared_again(self):
        project = self.project().ready()
        packet = self.calls(project)[0]
        code, lines = project.run(*packet)
        self.assertEqual(code, 0, lines)
        folder = Path(lines[0].removeprefix("packet: "))
        write_report(folder)
        check = self.calls(project, folder)[1]

        extra = project.write("docs/extra.txt", "extra\n")
        code, lines = project.run(*check)
        self.assertEqual(code, 4, lines)
        self.assertIn("docs/extra.txt", lines[0])

        extra.unlink()
        project.write("planwise/notes.md", "notes\n")
        project.commit()
        code, lines = project.run(*check)
        self.assertEqual(code, 0, lines)
        self.assertTrue(lines[0].startswith("counts: "), lines)

        finished = project.review.read_bytes()
        code, lines = project.run(*check)
        self.assertEqual(code, 4, lines)
        self.assertIn("is no skip record", lines[0])
        self.assertEqual(project.run(*packet)[0], 3)
        self.assertEqual(project.review.read_bytes(), finished)

        project.review.unlink()
        self.assertEqual(project.run(*packet)[0], 0)

    def test_what_may_be_deleted(self):
        section = reference("### When a Named File May Be Deleted")
        for title in ("The session created it, after the packet.", "It did not exist at the packet.",
                      "Git does not track it.", "The base does not hold it.", "Nothing needs it."):
            with self.subTest(title):
                self.assertRegex(section, rf"(?m)^\d\. \*\*{re.escape(title)}\*\*")
        self.assertIn("It never deletes and never restores a tracked file", section)

        project = self.project().ready()
        project.write("early.log", "from before the packet\n")
        code, lines = project.packet()
        self.assertEqual(code, 0, lines)
        folder = Path(lines[0].removeprefix("packet: "))
        (base,) = [re.search(r"[0-9a-f]{40}", line).group() for line in lines if line.startswith("base: ")]
        files = json.loads((folder / "packet.json").read_text(encoding="utf-8"))["files"]
        project.write("late.log", "after\n")
        project.write("late [1] file.log", "after\n")
        project.git("rm", "-q", "--cached", "src/old.py")
        calls = commands(section, "git ")
        self.assertEqual(len(calls), 2)

        def passes(path):
            """(check 2, check 3, check 4) for one path."""
            tracked, held = (subprocess.run(filled(call, repo=project.root.as_posix(), path=path, base=base),
                                            capture_output=True, text=True, check=False) for call in calls)
            return path not in files, tracked.returncode == 1, held.returncode == 0 and not held.stdout

        for path, expected in (
                ("late.log", (True, True, True)),
                ("late [1] file.log", (True, True, True)),
                ("src/app.py", (False, False, False)),  # tracked, and changed
                ("src/old.py", (True, True, False)),  # out of the index, but in the base
                ("early.log", (False, True, True))):  # only the packet knows it
            with self.subTest(path):
                self.assertEqual(passes(path), expected)

    def test_prompt_binds_the_reviewer_to_the_printed_folder(self):
        node = usable_node()
        project = self.project().ready()
        first, second = (project.packet()[1][0].removeprefix("packet: ") for _ in range(2))
        self.assertNotEqual(first, second)
        section = reference("## The Reviewer's Prompt")
        (prompt,) = re.findall(r'(?m)^>   prompt: "([^\r\n]*)"\r?$', section)
        (message,) = re.findall(r"(?ms)^```\n(Packet folder: .*?)^```$", section)
        texts = [text.replace("{packet folder}", first) for text in (prompt, message)]
        texts.append(f"{texts[0]} The newer one is `{second}`.")
        module = (PLUGIN / "hooks" / "agent-guard.ts").as_uri()
        code = (f"import {{ promptPacket }} from {json.dumps(module)}\n"
                "console.log(JSON.stringify(JSON.parse(process.argv[1]).map(promptPacket)))\n")
        done = subprocess.run([node, "--input-type=module", "-e", code, json.dumps(texts)],
                              capture_output=True, text=True, encoding="utf-8", check=False, timeout=60)
        self.assertEqual(done.returncode, 0, done.stderr)
        one, other, both = json.loads(done.stdout)
        for name, found in (("prompt", one), ("second round", other)):
            with self.subTest(name):
                self.assertIsNotNone(found)
                self.assertTrue(Path(found).samefile(first), found)
        self.assertIsNone(both)

    def test_blocks_are_counted_with_those_of_the_session(self):
        project = self.project().ready()
        folder = project.packed()
        rows = [*review_fixture.GOOD_ROWS[:3], "| 4 | Old files | MISSING | none | none | no loader was found |"]
        write_report(folder, rows)
        code, lines = project.check(folder, "--source", SOURCE, "--free-slots", "2")
        self.assertEqual(code, 0, lines)
        self.assertIn("candidates: 2 (3 gaps)", lines)
        blocks = lines[lines.index("candidates: 2 (3 gaps)") + 1:]
        path = project.root.parent / "Candidates-1.md"
        path.write_text("- label: own-finding\n  class: bug\n", encoding="utf-8")
        with path.open("a", encoding="utf-8") as out:
            out.write("\n".join(blocks) + "\n")
        self.assertEqual(auto_run.count_candidates(path), 3)
        labels = [line for line in blocks if line.startswith("- label: ")]
        sources = [line for line in blocks if line.startswith("  source: ")]
        self.assertEqual(sources, [f"  source: {SOURCE}"] * 2)
        for label in labels:
            with self.subTest(label):
                self.assertTrue(label.startswith("- label: release-review-"))
        self.assertEqual(len(labels), 2)


class LastOpenSessionTest(unittest.TestCase):
    def test_exactly_one_close_reads_none_alone(self):
        done, now, todo = "\u2705 COMPLETE", "\U0001f504 IN PROGRESS", "\u23f3 NOT STARTED"
        cases = (
            ("a later session is open", 1, (now, todo, todo), "NEXT: /", False),
            ("an earlier session is open", 3, (todo, done, now), "NEXT: none", True),
            ("no other session is open", 3, (done, done, now), "NEXT: none", False),
            ("the earlier session closes last", 1, (now, done, done), "NEXT: none", False))
        for name, closing, states, first, waits in cases:
            with self.subTest(name), tempfile.TemporaryDirectory() as holder:
                tree = resolver_fixture._PlanTree(Path(holder).resolve())
                config = tree.root / "planwise" / "config.yaml"
                config.write_text("project:\n  name: sample\n", encoding="utf-8")
                tree.master([("Sprint-01", f"Session-0{n}-Work{n}", state) for n, state in enumerate(states, start=1)])
                paths = [tree.orch(1, n) for n in (1, 2, 3)]
                run = subprocess.run([sys.executable, "-B", str(resolver_fixture.SCRIPT), "--config", str(config),
                                      "--orchestration", str(paths[closing - 1])],
                                     capture_output=True, text=True, encoding="utf-8", check=True)
                lines = run.stdout.splitlines()
                self.assertTrue(lines[0].startswith(first), lines)
                self.assertEqual([line.split(":")[0] for line in lines[1:]], ["Unfinished earlier"] if waits else [])


class StatusTest(closeout_fixture.CloseoutFixture):
    def test_a_report_with_gaps_changes_no_byte_of_the_closeout(self):
        plain = self.root
        with tempfile.TemporaryDirectory() as holder:
            other = Path(holder) / "copy"
            shutil.copytree(plain, other)
            report = other / "planwise" / "Plans" / "Alpha" / "ALP-Release-Review.md"
            report.write_bytes(FINISHED)
            before = self.files(plain)
            for root in (plain, other):
                self.config = root / "planwise" / "config.yaml"
                code, out = self.run_main("--apply", "--sprint-status", "COMPLETE", "--master-status", "COMPLETE")
                self.assertEqual(code, 0, out)
            self.assertEqual(report.read_bytes(), FINISHED)
            after = self.files(plain)
            self.assertNotEqual(after, before)
            reviewed = self.files(other)
            del reviewed[report.relative_to(other)]
            self.assertEqual(reviewed, after)
        self.assertEqual(self.status(self.master), "COMPLETE")

    def files(self, root):
        return {path.relative_to(root): path.read_bytes() for path in root.rglob("*") if path.is_file()}


class FreeSlotsTest(auto_fixture._AutoRunBase):
    def close_with(self, reserve):
        """(free slots, project, run) after a close that files every slot, with `reserve` slots kept free."""
        rule = reference("## In an Auto Run").split("\n2. ", 1)[1].split("\n3. ", 1)[0]
        per_session = int(re.search(r"- (\d+) minus the count of `label:` lines", rule).group(1))
        self.assertEqual(per_session, auto_run.MAX_ITEMS_PER_SESSION)
        project = self.new_project()
        project.one_session_plan()
        run = self.start(project, "--max-items", "20")
        state = project.state(run)
        state["counters"]["items_filed"] = 15
        project.state_path(run).write_text(json.dumps(state), encoding="utf-8")

        record = project.auto("--status", "--run", run)[2]["record"]
        own = auto_run.count_candidates(project.candidates("own-1", "own-2"))
        slots = max(0, min(per_session - own,
                           record["caps"]["max_items"] - record["counters"]["items_filed"] - own - reserve))
        count = own + slots
        code, _lines, payload = project.auto("--admit", "--run", run, "--count", str(count))
        self.assertEqual(code, 0, payload)
        filed = [f"{number + 3:03}" for number in range(count)]
        for item_id in filed:
            project.file_item(item_id, auto_fixture.S1)
        project.set_row(0, auto_fixture.DONE)
        labels = ["own-1", "own-2", *(f"release-review-requirement-{n}" for n in range(slots))]
        code, _lines, payload = project.auto("--boundary", "--run", run, "--outcome=COMPLETE",
                                             "--candidates-file", str(project.candidates(*labels)))
        self.assertEqual(code, 0, payload)
        self.assertEqual(project.state(run)["counters"]["items_filed"], 15 + count)
        # The backlog loop works the filed items to their end, so only the item cap can stop the run.
        project.finish_loop(payload["loop_run"], dict.fromkeys(filed, "COMPLETE"))
        project.git_commit_all()
        return slots, project, run

    def test_the_rule_keeps_the_run_below_its_cap(self):
        rule = reference("## In an Auto Run")
        reserve = int(re.search(r"this attempt's candidates file, minus (\d+)\.", rule).group(1))
        slots, project, run = self.close_with(reserve)
        self.assertEqual(slots, 2)
        code, _lines, payload = project.auto("--enter", "--run", run)
        self.assertEqual((code, project.state(run)["phase"]), (0, "done"), payload)

    def test_without_the_reserve_a_complete_plan_stops_on_the_cap(self):
        slots, project, run = self.close_with(0)
        self.assertEqual(slots, 3)
        self.assert_stopped(project, run, project.auto("--enter", "--run", run), "item-cap-reached", "enter")


if __name__ == "__main__":
    unittest.main()
