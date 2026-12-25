"""Review a finished plan against the request it was built from.

The reviewer is an agent that never sees the plan. This script freezes what it needs before
the work, hands it over after the work, and checks what comes back.

    release_review.py capture --plan-dir DIR --abbrev ABC
        [--request-file FILE|-] ... [--design-file FILE] ... [--item-file FILE] ...
        [--folder DIR ...] [--repo DIR ...] [--supersede] [--config PATH]
    release_review.py add-request --copy PATH [--request-file FILE|-] ... [--design-file FILE] ...
        [--item-file FILE] ... [--config PATH]
    release_review.py add-repo --copy PATH [--folder DIR ...] [--refresh] [--config PATH]
    release_review.py packet --plan PATH [--config PATH]
    release_review.py check --plan PATH --packet DIR --source TEXT [--free-slots N] [--config PATH]

`capture` writes `{Abbrev}-Requirements.md` in the plan folder and never overwrites one. The
file is a header with the date, the kind and the name of each source, and one base commit per
repo, then the source bytes, unchanged, each below its own `<!-- requirements:begin -->` line.
`--request-file -` reads the request from standard input. `--folder` names a folder or a file that
the work will change, and the script finds its repository. A second call with the same text finds
the copy and changes nothing. With `--supersede`, the copy of an unfinished attempt moves aside.

`add-request` appends what the person asks for later, and changes no other byte.

`add-repo` adds the base of each repository that a copy lacks, and fills a base that was `none`
because no repository was there yet. It changes no other byte. With `--refresh` it also moves each base to the current commit, for a plan that starts later than its
capture. It refuses that once a session of the plan has started.

`packet` builds a folder outside the project, named `planwise-release-review-<id>`. It holds
`task-statement.txt`, `items.txt`, `candidate.diff`, `files/`, `base/` and `packet.json`. The diff
runs from the base commit to the working tree and leaves the planwise files out. `base/` holds the
version before the change of each file that git treats as binary. The statement of a backlog item
is its title, Summary, Problem and Acceptance Criteria, because the rest describes the solution.

`check` reads `review.md` in the packet folder. It refuses an incomplete report, copies a good
one to `{Abbrev}-Release-Review.md` in the plan folder, and prints the verdict counts and one
candidate block per gap. It refuses a packet that no longer holds the current change. A skip and a
refusal write their reason to the same file. Nothing but an earlier skip record is ever replaced
there, so a finished review stays until someone deletes it.

Exit 0 done, 1 refused, 2 a usage error or a wrong path in an argument, 3 skipped, 4 a refusal of
`check` that no change of the report can cure. So exit 1 of `check` always means that the reviewer
can correct the report. A refusal line starts with `refused: ` and a skip line with `skipped: `.
"""

import argparse
import contextlib
import datetime
import hashlib
import itertools
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
from dataclasses import dataclass, field
from pathlib import Path

sys.dont_write_bytecode = True  # an installed plugin must not grow scripts/__pycache__

from atomic_replace import (
    discard_temp,
    rename_retrying,
    replace_retrying,
    write_text_atomic,
)
from config_loader import CONFIG_READ_ERRORS, get_release_review, load_config
from install_check import main_checkout_root
from markdown_parser import split_row_cells

PACKET_PREFIX = "planwise-release-review-"
REPORT_HEADER = "| # | Requirement | Verdict | File | Function | Difference |"
REPORT_NAME = "review.md"
BASE_FOLDER = "base"
REQUIREMENTS_SUFFIX = "-Requirements.md"
REVIEW_SUFFIX = "-Release-Review.md"
MASTER_SUFFIX = "-Master-Plan.md"
BEGIN_LINE = "<!-- requirements:begin -->"
KINDS = ("request", "design", "item")
TYPED_REQUEST = "typed request"  # the name of a request that no file holds
SWITCHED_OFF = "context.release_review is off"
# Git's own names for a tree with no file, in a sha1 and in a sha256 repository. As a base they
# mean that everything is new.
EMPTY_TREES = ("4b825dc642cb6eb9a060e54bf8d69288fbee4904",
               "6ef19b41225c5369f1c104d45d8d85efa9b057b53b14b4b9b939dd74decc5321")
# The files that `build` reads or writes beside a requirements copy: a manifest or a spec, the
# bodies, and a Master Plan. One of them shows that a plan uses the copy.
PLAN_FILES = ("*.json", "*-bodies-*.md", f"*{MASTER_SUFFIX}")
VERDICTS = ("DONE", "PARTIAL", "MISSING", "N/A")
GAPS = ("PARTIAL", "MISSING")
SCHEMA_VERSION = 1
GIT_TIMEOUT = 60
NESTED_LIMIT = 20  # how many paths of one repo git may refuse before the repo is skipped
# MAX_ITEMS_PER_SESSION of auto_run.py owns this number. Importing that module would load a run driver.
DEFAULT_FREE_SLOTS = 8
# The sections of a backlog item that say what is asked. The others describe the solution.
ASKING_SECTIONS = ("summary", "problem", "problem statement", "acceptance criteria")
SOLUTION_SECTIONS = ("proposed solution", "solution", "resolution", "files touched")  # left out below an asking heading too
# The sections that carry no requirement. An asking heading below one of them does not count.
CLOSED_SECTIONS = (*SOLUTION_SECTIONS, "verification", "implementation", "open questions", "related", "loop decision", "notes")
SHOWN_PATHS = 5  # how many changed paths the refusal of an outdated packet names

DONE, REFUSED, USAGE, SKIPPED, BLOCKED = 0, 1, 2, 3, 4

# Variables that would point git at another repository than the folder it runs in, and variables
# that would change how it reads a pathspec or writes a diff.
_GIT_VARIABLES = (
    "GIT_DIR", "GIT_WORK_TREE", "GIT_INDEX_FILE", "GIT_PREFIX", "GIT_COMMON_DIR", "GIT_OBJECT_DIRECTORY",
    "GIT_LITERAL_PATHSPECS", "GIT_GLOB_PATHSPECS", "GIT_NOGLOB_PATHSPECS", "GIT_ICASE_PATHSPECS",
    "GIT_DIFF_OPTS", "GIT_EXTERNAL_DIFF", "GIT_ATTR_SOURCE")
# The packet and the check compare the same bytes, so no setting of a user may change the diff.
_DIFF_COMMAND = (
    "-c", "core.quotepath=false", "-c", "diff.suppressBlankEmpty=false", "-c", "diff.context=3",
    "-c", "diff.interHunkContext=0", "-c", "diff.autoRefreshIndex=true", "diff", "-O/dev/null", "--no-color",
    "--no-ext-diff", "--no-textconv", "--no-renames", "--relative", "--full-index", "--diff-algorithm=myers",
    "--indent-heuristic", "--submodule=short", "--ignore-submodules=dirty")

UNNAMED_REPO = "it is a nested repo that the requirements file does not name"
DIRTY_REPO = "it is a nested repo with uncommitted changes, and the requirements file does not name it"
UNBORN_REPO = "it is a nested repo with no commit, and the requirements file does not name it"

_LINE_END_RE = re.compile(r"\r\n|\r|\n")
_SKIP_RECORD_RE = re.compile(r"# Release Review\n\n\*\*Recorded:\*\* [0-9-]{10}\n\nskipped: [^\n]*\n")
_UNBORN_RE = re.compile(r"error: '(.+?)/?' does not have a commit checked out")
# The lines in which git names a path that it cannot take. The first group is the path.
_REFUSED_PATH_RES = (
    _UNBORN_RE, re.compile(r"error: invalid path '(.+)'"), re.compile(r"error: open\(\"(.+)\"\): .*"),
    re.compile(r"error: readlink\(\"(.+)\"\): .*"), re.compile(r"error: unable to index file '(.+)'"),
    re.compile(r"error: unable to add '(.+)' to index"), re.compile(r"fatal: cannot hash (.+)"),
    re.compile(r"fatal: unable to stat '(.+)': .*"))
_CLOSED_FOLDER_RE = re.compile(r"warning: could not open directory '(.+?)/?': (.*)")
_BEGIN_RE = re.compile(r"(?:\A|(?<=[\r\n]))[ \t]*" + re.escape(BEGIN_LINE) + r"[ \t]*(?:\r\n|\r|\n|\Z)")
_ABBREV_RE = re.compile(r"[A-Z][A-Z0-9]{1,5}")
_BASE_RE = re.compile(r"\*\*Base commit:\*\* `(.+)` (?:([0-9a-f]{40,64})|none \((.*)\))")
_SOURCE_RE = re.compile(r"\*\*Source:\*\* (request|design|item) `.*`(?: \(added [0-9-]{10}\))?")
_CAPTURED_RE = re.compile(r"\*\*Captured:\*\* ([0-9]{4}-[0-9]{2}-[0-9]{2})")
_PATH_IN_ERROR_RE = re.compile(r"(?::|\bat|\bin)?\s+(?:['\"]|\S*[\\/]).*")
_STATUS_RE = re.compile(r"\*\*(?:Session )?Status:\*\*[ \t]*(.*)")
# The status words of a plan that nobody runs yet. A word that nobody knows counts as started.
_NOT_STARTED_RE = re.compile(r"\Z|NOT STARTED|PENDING|PLANN|READY|DRAFT|REVIEWED|APPROVED|NEEDS FIXES")
_COMMENT_RE = re.compile(r"<!--.*?(?:-->|\Z)", re.DOTALL)
_LINK_RE = re.compile(r"\[[^\]]*\]\(<?([^)>]*)>?\)")

_YAML_KEY_RE = re.compile(r"[\w.-]+[ \t]*:(?:[ \t]|\Z)")
_QUOTE_RE = re.compile(r"([ \t]*)((?:>[ \t]?)+)")
_CODE_OR_COMMENT_RE = re.compile(r"(?<!`)(`+)(?!`).+?(?<!`)\1(?!`)|<!--")
_HEADING_RE = re.compile(r"[ ]{0,3}(#{1,6})(?:[ \t]+(.*))?")
_RULE_RE = re.compile(r"[ ]{0,3}([-*_])(?:[ \t]*\1){2,}[ \t]*")
_UNDERLINE_RE = re.compile(r"[ ]{0,3}=+[ \t]*")
_TITLE_UNDERLINE_RE = re.compile(r"[ ]{0,3}(?:(=+)|-{4,})[ \t]*")
_TITLE_NUMBER_RE = re.compile(r"[0-9]+(?:\.[0-9]+)*[.)]?\s+")
# What may follow a section name: nothing, a number, or a mark that does not join two words.
_TITLE_SUFFIX_RE = re.compile(r"\Z|\s+[0-9]|(?![-'\u2019]\w)\s*[^\w\s]")
# Where a sentence ends inside a paragraph: after `;`, or after `.`, `!` or `?` before a new start.
_SENTENCE_END_RE = re.compile(r";\s+|(?<!\be\.g)(?<!\bi\.e)(?<!\betc)(?<!\bvs)[.!?][`*_\"')\]]*\s+(?![a-z])")
# A bullet, `1.`, `1)`, `(1)`, `a)` or `(a)`. Groups 2 and 3 hold the number or letter, group 4 the text.
_LIST_RE = re.compile(
    r"([ \t]*)(?:\u2022|(?:[-*+]|\(?([0-9]{1,9}|[A-Za-z])\)|([0-9]{1,9})\.)(?=[ \t]|\Z))[ \t]*(.*)")
_FENCE_RE = re.compile(r"(`{3,}|~{3,})(.*)")
_FRONTMATTER_TITLE_RE = re.compile(r"title:[ \t]*(.*)")
_CHECKBOX_RE = re.compile(r"\[[ xX]\](?:[ \t]+|\Z)")
_SEPARATOR_CELL_RE = re.compile(r":?-+:?")


class CaptureRefused(Exception):
    """A command on the requirements copy wrote nothing. The message is the text after `refused: `,
    and `details` holds the lines to print before it, one per source that cannot be used."""

    def __init__(self, message: str, details=()):
        super().__init__(message)
        self.details = list(details)


class UsageError(Exception):
    """A wrong path in an argument. The message is the text after `error: `."""


class GitFailed(Exception):
    """A git call that did not run, or that ended with an error. `output` is its error output."""

    def __init__(self, message: str, output: str = ""):
        super().__init__(message)
        self.output = output


class RepoSkipped(Exception):
    """One repo that cannot be compared. The message is the repo reason."""


class Skipped(Exception):
    """The review does not run. The message is the text after `skipped: `."""


def _posix(path) -> str:
    """An absolute path with forward slashes."""
    return Path(os.path.abspath(path)).as_posix()


def _one_line(value) -> str:
    return " ".join(str(value).split())


def _today() -> str:
    return datetime.datetime.now().astimezone().date().isoformat()


# ---------------------------------------------------------------- git


def _git(cwd: Path, *args: str, index: "Path | None" = None, data: "bytes | None" = None) -> subprocess.CompletedProcess:
    """One git call in `cwd`, on the index copy `index` when one is given. The output is bytes,
    because a diff holds the line ends and the encodings of its files. The error text is a string."""
    env = {key: value for key, value in os.environ.items() if key not in _GIT_VARIABLES}
    env["LC_ALL"] = "C"  # the reasons below read git's English messages
    if index is not None:
        env["GIT_INDEX_FILE"] = str(index)
    try:
        done = subprocess.run(["git", *args], cwd=cwd, env=env, capture_output=True, input=data,
                              timeout=GIT_TIMEOUT, check=False)
    except subprocess.TimeoutExpired as exc:
        verb = "diff" if args[0] == "-c" else args[0]
        raise GitFailed(f"git {verb} did not finish in {GIT_TIMEOUT} s") from exc
    except OSError as exc:
        raise GitFailed(_one_line(exc)) from exc
    done.stderr = done.stderr.decode("utf-8", "replace")
    return done


def _git_error(done: subprocess.CompletedProcess) -> str:
    """The first line of the error output. A line-end warning in front of it is not the error."""
    lines = [line.strip() for line in done.stderr.splitlines() if line.strip()]
    errors = [line for line in lines if not line.startswith(("warning:", "hint:"))]
    return (errors or lines or [f"exit code {done.returncode}"])[0]


def _git_bytes(cwd: Path, *args: str, index: "Path | None" = None, data: "bytes | None" = None) -> bytes:
    done = _git(cwd, *args, index=index, data=data)
    if done.returncode != 0:
        raise GitFailed(_git_error(done), done.stderr)
    return done.stdout


def _git_path(raw: bytes) -> str:
    """A path that git printed, as the file system takes it."""
    try:
        return os.fsdecode(raw)
    except UnicodeDecodeError:  # Windows, where no file can have this name
        return raw.decode("utf-8", "replace")


def _shown_path(path: str) -> str:
    """`path` as a reader of the diff sees it: a byte that is no UTF-8 becomes U+FFFD."""
    try:
        return path.encode("utf-8", "surrogateescape").decode("utf-8", "replace")
    except UnicodeEncodeError:
        return path.encode("utf-8", "replace").decode("utf-8")


# ------------------------------------------------- the requirements text


def _blocks(text: str) -> "list[str]":
    """The text after each begin line, up to the next one. Empty when there is no begin line."""
    marks = list(_BEGIN_RE.finditer(text))
    ends = [mark.start() for mark in marks[1:]] + [len(text)]
    return [text[mark.end():end] for mark, end in zip(marks, ends)]


@dataclass
class _Line:
    text: str
    raw: str = ""  # the source line with its line end
    quote: int = 0  # how many `>` stood in front of it
    fenced: bool = False


@dataclass(eq=False)
class _Unit:
    """A paragraph or a list item. A paragraph has the indent -1."""

    indent: int = -1
    parts: "list[str]" = field(default_factory=list)
    column: int = 0  # where the text of a list item starts
    context: str = ""  # the lead-in that this unit stands under
    before_lead_in: "str | None" = None  # the sentences before the closing clause, in a lead-in

    def text(self) -> str:
        return _one_line(" ".join(self.parts))

    def lead_in(self) -> str:
        """The clause that introduces the list or table below, or an empty string when there is
        none. The sentences before it stay an item of their own."""
        text = self.text()
        if not text.rstrip("*_` ").endswith(":"):
            return ""
        # A mark inside a code span ends no sentence.
        ends = [match.end() for match in _SENTENCE_END_RE.finditer(text) if text.count("`", 0, match.end()) % 2 == 0]
        start = ends[-1] if ends else 0
        self.before_lead_in = text[:start].strip()
        return f"{self.context} {text[start:]}".strip()

    def item(self) -> str:
        """The requirement, under the lead-in that gives it its sense, such as "It must not:"."""
        text = self.text() if self.before_lead_in is None else self.before_lead_in
        return f"{self.context} {text}".strip() if text else ""


def _fenced(lines: "list[str]") -> "set[int]":
    """Indexes of the lines inside a fence that closes, the fence lines included.

    The closing line has the mark of the opening one, at least as long. A backtick line whose rest
    holds a backtick is a code span. An opener that never closes hides nothing. The shared
    `fenced_lines` nests fences for the plugin's own templates, and these texts are not nested.
    """
    inside, i = set(), 0
    while i < len(lines):
        opener = _FENCE_RE.fullmatch(lines[i].strip())
        if opener and not (opener.group(1)[0] == "`" and "`" in opener.group(2)):
            mark = opener.group(1)
            for j in range(i + 1, len(lines)):
                closer = lines[j].strip()
                if len(closer) >= len(mark) and not closer.strip(mark[0]):
                    inside.update(range(i, j + 1))
                    i = j
                    break
        i += 1
    return inside


def _without_frontmatter(lines: "list[str]") -> "list[str]":
    """A leading `---` that opens no YAML key is a horizontal rule, and its text stays."""
    if len(lines) < 2 or lines[0].rstrip() != "---" or not _YAML_KEY_RE.match(lines[1]):
        return lines
    for i, line in enumerate(lines[1:], start=1):
        if line.rstrip() in ("---", "..."):
            return lines[i + 1:]
    return lines


def _without_comments(lines: "list[_Line]") -> None:
    """Remove each HTML comment that closes. One inside a code span or a fence is text."""
    last_close = max((i for i, line in enumerate(lines) if "-->" in line.text), default=-1)
    inside = False
    for i, line in enumerate(lines):
        if line.fenced and not inside:
            continue
        text, kept, pos = line.text, "", 0
        line.fenced = False  # a fence that starts inside a comment goes with it
        while True:
            if inside:
                end = text.find("-->", pos)
                if end < 0:
                    break
                pos, inside = end + len("-->"), False
            mark = _CODE_OR_COMMENT_RE.search(text, pos)
            if mark is None:
                kept += text[pos:]
                break
            if mark.group() == "<!--" and (i < last_close or "-->" in text[mark.end():]):
                kept += text[pos:mark.start()]
                pos, inside = mark.end(), True
            else:
                kept += text[pos:mark.end()]
                pos = mark.end()
        line.text = kept


def _read_lines(text: str) -> "list[_Line]":
    pieces = re.split(f"({_LINE_END_RE.pattern})", text)
    raw = _without_frontmatter(pieces[0::2])
    whole = [line + end for line, end in zip(pieces[0::2], [*pieces[1::2], ""])][-len(raw):]
    outer = _fenced(raw)
    lines = []
    for i, line in enumerate(raw):
        quote = None if i in outer else _QUOTE_RE.match(line)
        if quote:
            lines.append(_Line(quote.group(1) + line[quote.end():], whole[i], quote.group(2).count(">")))
        else:
            lines.append(_Line(line, whole[i], 0, i in outer))
    start = 0
    while start < len(lines):  # a fence inside a quote ends with the quote at the latest
        end = start + 1
        while end < len(lines) and bool(lines[end].quote) == bool(lines[start].quote):
            end += 1
        if lines[start].quote:
            for i in _fenced([line.text for line in lines[start:end]]):
                lines[start + i].fenced = True
        start = end
    _without_comments(lines)
    _mark_underlined_titles(lines)
    return lines


def _mark_underlined_titles(lines: "list[_Line]") -> None:
    """Write each underlined title as a `#` heading. A title is one line on its own that ends no
    sentence. A `---` line of three dashes stays a horizontal rule, because an author who draws a
    rule right below a requirement must not lose the requirement."""
    for i in range(1, len(lines)):
        title, line = lines[i - 1], lines[i]
        underline = None if line.fenced or line.quote or title.fenced or title.quote else _TITLE_UNDERLINE_RE.fullmatch(line.text)
        words = title.text.strip()
        if (underline and words and words[-1] not in ".;,!?|" and (i == 1 or not lines[i - 2].text.strip())
                and not _LIST_RE.fullmatch(title.text) and not _HEADING_RE.fullmatch(title.text)):
            title.text, line.text = f"{'#' if underline.group(1) else '##'} {words}", ""


def _heading(line: _Line) -> "tuple[int, str] | None":
    """(level, title in lower case without marks and number), or None for another line. A quoted
    heading belongs to the quoted text, not to this one."""
    match = None if line.fenced or line.quote else _HEADING_RE.fullmatch(line.text)
    if not match:
        return None
    title = _one_line((match.group(2) or "").replace("`", "")).strip(" #*_:").lower()
    return len(match.group(1)), _TITLE_NUMBER_RE.sub("", title, count=1) if _TITLE_NUMBER_RE.match(title) else title


def _titled(title: str, titles: "tuple[str, ...]") -> bool:
    """True when `title` is one of the `titles`, also with a suffix such as `(v2)`. The names that
    leave no doubt take a suffix in words too. `Summary of the solution` is no summary."""
    for name in titles:
        if title.startswith(name):
            rest = title[len(name):]
            if _TITLE_SUFFIX_RE.match(rest) or (
                    name in ("acceptance criteria", *SOLUTION_SECTIONS) and not re.match(r"[\w-]", rest)):
                return True
    return False


def _item_title(headings: "dict[int, tuple[int, str]]") -> "int | None":
    """The line of the item's title, or None when its first heading is a section like the others.

    A first heading at level 1 is the title, whatever its words, unless it is a section name and
    another section stands at level 1 too. A lower one is the title when all others are below it."""
    first = next(iter(headings), None)
    if first is None:
        return None
    level, title = headings[first]
    others = [heading for i, heading in headings.items() if i != first]
    known = _titled(title, ASKING_SECTIONS) or title in CLOSED_SECTIONS
    if level == 1:
        is_title = not (known and any(other == 1 for other, _title in others))
    else:
        is_title = not known and all(other > level for other, _title in others)
    return first if is_title else None


def _sections(lines: "list[_Line]", titles: "tuple[str, ...]") -> "list[_Line]":
    """The lines of each section with one of the `titles`, its heading first.

    A section ends at the next heading of the same or a higher level. It does not open below a
    heading of CLOSED_SECTIONS, because a `### Summary` of the solution is no request. The title of
    the item opens and closes nothing.
    """
    headings = {i: heading for i, line in enumerate(lines) if (heading := _heading(line))}
    headings.pop(_item_title(headings), None)
    kept, opened, closed, cut = [], 0, 0, 0  # the levels of the open sections, 0 for none
    for i, line in enumerate(lines):
        if i in headings:
            level, title = headings[i]
            opened, closed, cut = (0 if level <= mark else mark for mark in (opened, closed, cut))
            if opened:
                cut = cut or (level if _titled(title, SOLUTION_SECTIONS) else 0)
            elif not closed and _titled(title, titles):
                opened = level
            elif not closed and _titled(title, CLOSED_SECTIONS):
                closed = level
        if opened and not cut:
            kept.append(line)
    return kept


def _item_statement(block: str) -> str:
    """What a backlog item asks for: its title, Summary, Problem and Acceptance Criteria. A text
    with no item under these headings is the whole text."""
    lines = _read_lines(block)
    kept = _sections(lines, ASKING_SECTIONS)
    if not _block_items(kept):
        return block
    title = next((line.text.strip() for line in lines if (_heading(line) or (0,))[0] == 1), "")
    if not title:
        front = _LINE_END_RE.split(block)[:-len(lines)]
        named = next((match for match in map(_FRONTMATTER_TITLE_RE.fullmatch, front) if match), None)
        title = f"# {named.group(1).strip().strip(chr(34) + chr(39))}" if named else ""
    return (f"{title}\n\n" if title else "") + "".join(line.raw for line in kept)


def _opens_table(lines: "list[_Line]", i: int) -> bool:
    if i + 1 >= len(lines) or lines[i + 1].fenced or "|" not in lines[i].text or "|" not in lines[i + 1].text:
        return False
    cells = split_row_cells(lines[i + 1].text)
    return (all(_SEPARATOR_CELL_RE.fullmatch(cell) for cell in cells)
            and len(cells) == len(split_row_cells(lines[i].text)))


def _block_items(lines: "list[_Line]") -> "list[str]":
    units: list[_Unit] = []
    stack: list[_Unit] = []  # the open list items, outermost first
    before = None  # the unit that stands directly before this line
    paragraph = None  # the paragraph that this line can continue
    blank, quote, i = True, 0, 0

    def new_unit(indent: int, text: str, context: str = "") -> _Unit:
        units.append(_Unit(indent, [text], context=context))
        return units[-1]

    while i < len(lines):
        line, text = lines[i], lines[i].text
        i += 1
        if line.fenced or not text.strip():
            blank, paragraph = True, None
            if line.fenced:
                before = None  # the fence stands between the unit and what follows
            continue
        if line.quote > quote:  # a quote starts a new block. A line without its `>` can continue one
            stack, paragraph = [], None
        quote = line.quote
        underline = paragraph is not None and _UNDERLINE_RE.fullmatch(text)
        if underline or _HEADING_RE.fullmatch(text) or _RULE_RE.fullmatch(text):
            if underline:
                units.remove(paragraph)
            stack, before, paragraph, blank = [], None, None, False
            continue
        if _opens_table(lines, i - 1):
            context = before.lead_in() if before is not None else ""
            i += 1
            while i < len(lines) and not lines[i].fenced and "|" in lines[i].text:
                cells = split_row_cells(lines[i].text)
                if any(cells):
                    new_unit(-1, " / ".join(cells), context)
                i += 1
            before, paragraph, blank = None, None, True
            continue
        indent = len(text.expandtabs(4)) - len(text.expandtabs(4).lstrip())
        marker = _LIST_RE.fullmatch(text)
        # A number other than 1 inside running text is a wrapped line, such as "in\n2024. Then". The
        # same holds inside a list item, for a line that starts at the text of the item or deeper.
        order = (marker.group(2) or marker.group(3) or "1") if marker else ""
        running = paragraph is not None or (not blank and stack and indent >= stack[-1].column)
        if marker and not (running and order.lstrip("0") not in ("1", "a", "A")):
            context = ""
            while stack and stack[-1].indent >= indent:
                context = stack.pop().context  # the last one is the item before, in the same list
            if before is not None and (before.indent < 0 or before in stack):
                context = before.lead_in()
            before = new_unit(indent, _CHECKBOX_RE.sub("", marker.group(4), count=1), context)
            before.column = len(text[:marker.start(4)].expandtabs(4))
            stack.append(before)
            paragraph, blank = None, False
            continue
        if blank:
            while stack and stack[-1].indent >= indent:
                stack.pop()
        if paragraph is None and stack:
            before = stack[-1]
            before.parts.append(text)
        elif paragraph is not None:
            paragraph.parts.append(text)
        else:
            before = paragraph = new_unit(-1, text)
        blank = False
    return [item for item in (unit.item() for unit in units) if item]


def _header(text: str) -> "list[str]":
    """The lines of a requirements copy above its first begin line."""
    begin = _BEGIN_RE.search(text)
    return [line.strip() for line in _LINE_END_RE.split(text[:begin.start()])] if begin else []


def _header_kind(header: "list[str]") -> str:
    return next((line.removeprefix("**Kind:**").strip() for line in header if line.startswith("**Kind:**")), "")


def _block_kinds(text: str, kind: str) -> "list[str]":
    """The kind of each block of a copy. The `**Source:**` lines stand for the last blocks, because
    an older copy has none for its first ones, and those have `kind`."""
    stated = [match.group(1) for match in map(_SOURCE_RE.fullmatch, _header(text)) if match]
    count = len(_blocks(text))
    return [kind] * (count - len(stated)) + stated if len(stated) <= count else [kind] * count


def requirement_items(kind: str, text: str) -> "list[str]":
    """The requirement items of `text`, one line each, in order.

    `text` is a requirements copy or a plain source. Each `requirements:begin` block is read on
    its own, by the kind that the header states for it, else by `kind`. The header above the first
    block is no part of the text. A `---` line of three dashes is always a horizontal rule. A
    backlog item gives its acceptance criteria, else its summary and problem, else its whole text:
    the first of them that holds an item.
    """
    items = []
    blocks = _blocks(text)
    for block_kind, block in zip(_block_kinds(text, kind), blocks) if blocks else [(kind, text)]:
        lines = _read_lines(block)
        parts = [lines]
        if block_kind == "item":
            parts = [_sections(lines, ("acceptance criteria",)), _sections(lines, ASKING_SECTIONS), lines]
        items += next((found for part in parts if (found := _block_items(part))), [])
    return items


def _numbered(items: "list[str]") -> str:
    """The text of `items.txt`."""
    return "".join(f"{n}. {item}\n" for n, item in enumerate(items, start=1))


def _binding(abbrev: str, items: "list[str]") -> str:
    """The hash that ties a packet to its plan and its requirements. The packet holds no plan name,
    because the reviewer must not learn which plan the change comes from."""
    return hashlib.sha256(f"{abbrev}\n{_numbered(items)}".encode()).hexdigest()


# ------------------------------------------------------------- capture


_FOLDER_KEYS = ("_plans_dir", "_backlog_dir", "_archive_dir", "_lessons_dir", "_feedback_dir")


def _is_flat(config: dict) -> bool:
    """True when `config.yaml` sits in the project root, beside the code, and not in a planwise
    folder of its own. The key `project.planwise_root` says so. Without it, or when the folder has
    another name by now, the surest sign decides."""
    planwise = Path(config["_planwise_root"]).resolve()
    parent = planwise.parent
    project = config.get("project")
    value = project.get("planwise_root") if isinstance(project, dict) else None
    if isinstance(value, str) and value.strip():
        value = os.path.normpath(value.strip())
        if value == ".":
            return True
        if Path(value).name.casefold() == planwise.name.casefold():
            return False
    for folder in (planwise, parent):
        if (folder / ".claude" / "rules" / "planwise").is_dir():  # init installs the rules in the project root
            return folder == planwise
    inside = [Path(config[key]).resolve() for key in _FOLDER_KEYS if config.get(key)]
    tops = {path.relative_to(planwise).parts for path in inside if path.is_relative_to(planwise) and path != planwise}
    if len(tops) > 1 and len({parts[0] for parts in tops}) == 1 and all(len(parts) > 1 for parts in tops):
        return True  # every folder is below one other folder, which is the planwise folder
    owns_repo = (planwise / ".git").exists()
    in_repo = any((folder / ".git").exists() for folder in (parent, *parent.parents))
    if owns_repo and not in_repo:
        return True
    if planwise.name == "planwise" or owns_repo:
        return False
    known = {parts[0] for parts in tops}
    return any(path.is_dir() and not path.name.startswith(".") and path.name not in known for path in planwise.iterdir())


def _project_root(config: dict) -> Path:
    return Path(config["_planwise_root" if _is_flat(config) else "_project_root"]).resolve()


def _default_repos(config: dict) -> "list[Path]":
    """The project root, and the planwise folder when it is a repo of its own."""
    root, planwise = _project_root(config), Path(config["_planwise_root"]).resolve()
    return [root, planwise] if planwise != root and (planwise / ".git").exists() else [root]


def _label(repo: Path, root: Path) -> str:
    return repo.relative_to(root).as_posix() if repo.is_relative_to(root) else repo.as_posix()


def _empty_tree(repo: Path) -> str:
    return _git_bytes(repo, "hash-object", "-t", "tree", "--stdin", data=b"").decode().strip()


def _head_commit(repo: Path) -> str:
    """The commit of HEAD, the empty tree in a repository without a commit, or `none (reason)`. No
    reason stops a capture. The copy is committed, so a reason names no path."""
    try:
        head = _git(repo, "rev-parse", "--verify", "HEAD")
        if head.returncode == 0:
            return head.stdout.decode().strip()
        probe = _git(repo, "rev-parse", "--git-dir")
        if probe.returncode == 0:
            return _empty_tree(repo)
    except GitFailed as exc:
        return f"none (git failed: {_PATH_IN_ERROR_RE.sub('', str(exc))})"
    error = _git_error(probe)
    if "not a git repository" in error:
        return "none (not a git repository)"
    return f"none (git failed: {_PATH_IN_ERROR_RE.sub('', error)})"


def _near(path: Path) -> "Path | None":
    """The nearest existing folder at or above `path`, or None on a drive that does not exist."""
    return next((folder for folder in (path, *path.parents) if folder.is_dir()), None)


def _commit_at(path: Path) -> str:
    """The base commit for `path`. A planned folder has the one of its nearest existing parent."""
    near = _near(path)
    return _head_commit(near) if near else "none (the folder does not exist)"


def _open_repo(folder: Path) -> "tuple[Path | None, str]":
    """(the top folder of the repository that holds `folder`, the reason why git cannot open it).
    Both are empty for a folder in no repository."""
    try:
        done = _git(folder, "rev-parse", "--show-toplevel")
    except GitFailed as exc:
        return None, str(exc)
    if done.returncode == 0:
        return Path(_git_path(done.stdout.rstrip(b"\r\n"))).resolve(), ""
    error = _git_error(done)
    return None, "" if "not a git repository" in error else error


class _Layout:
    """How a label of the copy leads to a folder, in the main checkout and in a linked worktree.

    A label inside the repository of the project leads from the project root, because the work of a
    worktree happens in the worktree. Any other label leads from the project root of the main
    checkout. A worktree sits elsewhere, so its own way to the same folder is another one."""

    def __init__(self, root: Path):
        main = main_checkout_root(root)
        self.root, self.top = root, _open_repo(root)[0] if root.is_dir() else None
        self.anchor = main.resolve() if main else root
        self.main_top = _open_repo(self.anchor)[0] if main and self.anchor.is_dir() else None

    def shares(self, path: Path) -> bool:
        """True for a path in the repository, or the worktree, that holds the project."""
        return path.is_relative_to(self.root) or (self.top is not None and path.is_relative_to(self.top))

    def label(self, path: Path) -> str:
        """The label names no home folder, unless the way leads through one. Another drive has no
        such way, and its label is the full path."""
        if path.is_relative_to(self.root):
            return path.relative_to(self.root).as_posix()
        try:
            return Path(os.path.relpath(path, self.root if self.shares(path) else self.anchor)).as_posix()
        except ValueError:
            return path.as_posix()

    def folder(self, label: str) -> Path:
        path = (self.root / label).resolve()
        return path if self.shares(path) else (self.anchor / label).resolve()

    def holds(self, path: Path) -> bool:
        """True when a label leads somewhere: to a path that exists, or to a planned or deleted one
        in the repository of the project."""
        return path.exists() or self.shares(path)

    def twin(self, path: Path) -> Path:
        """The same path in this worktree, for a path in the main checkout of the project."""
        if self.main_top is None or self.top is None or self.shares(path) or not path.is_relative_to(self.main_top):
            return path
        near = _near(path)
        top = _open_repo(near)[0] if near else None
        here = self.top / path.relative_to(self.main_top)
        if top == self.main_top:
            return here
        nested = top is not None and top.is_relative_to(self.main_top) and (self.top / top.relative_to(self.main_top)).is_dir()
        return here if nested else path


def _is_known_ignored(folder: Path, path: Path) -> bool:
    """False too when git cannot tell, because then the repository is worth recording."""
    try:
        return _is_ignored(folder, str(path))
    except GitFailed:
        return False


def _find_repos(layout: _Layout, known: "list[Path]", folders) -> "tuple[list[Path], list[str]]":
    """(the paths to record beside the `known` ones, notes) for the `folders` the work will change.

    A folder may not exist yet, so its nearest existing parent answers. A folder of the project
    counts as the project root. When the project is a part of a larger repository, a folder or a
    file outside the project in that repository is recorded alone, never the whole repository. Any
    other folder stands for its whole repository. A folder in no repository, or in one that git
    cannot open, is recorded too, so the review names it as not reviewed."""
    tops = {path: _open_repo(near)[0] for path in {layout.root, *known} if (near := _near(path))}
    found, notes = [], []
    for given in folders:
        path = layout.twin(Path(given).resolve())
        near = _near(path)
        if near is None:
            notes.append(f"note: {path.as_posix()} leads to no existing folder, so the review cannot see it")
            continue
        top, reason = _open_repo(near)
        if reason:
            notes.append(f"note: git cannot open the repository of {path.as_posix()} ({reason}), so the review cannot see it")
            target = next((folder for folder in (near, *near.parents) if (folder / ".git").exists()), near)
            if target not in (*known, *found):
                found.append(target)
                tops[target] = target  # no other folder belongs to it
            continue
        if top is None:
            notes.append(f"note: {path.as_posix()} is in no git repository, so the review cannot see it")
            # A path that does not exist yet is a file when it has a suffix, and a file has no base of its own.
            target = path.parent if path.is_file() or (path.suffix and not path.exists()) else path
        elif path != top and _is_known_ignored(near, path):
            notes.append(f"note: {path.as_posix()} is ignored by git, so the review cannot see it")
            continue
        elif top == layout.top:
            target = layout.root if path.is_relative_to(layout.root) else path
        else:
            target = top
        if any(tops.get(folder) == top and target.is_relative_to(folder) for folder in (*known, *found)):
            continue
        found = [folder for folder in found if not (tops.get(folder) == top and folder.is_relative_to(target))]
        found.append(target)
        tops[target] = top
    return found, notes


def _is_session_design(source, data: bytes, layout: _Layout, config: dict) -> bool:
    """True for a text that a session wrote, because the copy must hold the person's own words.

    Claude Code writes its plans below the user's config folder, or below `.claude/plans` of the
    project. The plans folder of planwise can have that very path, and it holds no session plan."""
    # Imported here: only a capture needs it, and plan_register itself calls `capture`.
    from plan_register import PLAN_MODE_FIRST_LINE, first_text_line

    chain_line = re.escape(PLAN_MODE_FIRST_LINE).replace(re.escape("{chain}"), r"\S+")
    if re.fullmatch(chain_line, first_text_line(data) or ""):
        return True
    if isinstance(source, bytes):
        return False
    homes = [layout.root / ".claude", layout.anchor / ".claude"]
    with contextlib.suppress(RuntimeError):  # a user without a home folder
        homes.append(Path.home() / ".claude")
    if os.environ.get("CLAUDE_CONFIG_DIR"):
        homes.append(Path(os.environ["CLAUDE_CONFIG_DIR"]))
    path, planwise = source.resolve(), Path(config["_plans_dir"]).resolve()
    return not path.is_relative_to(planwise) and any(path.is_relative_to((home / "plans").resolve()) for home in homes)


def _read_source(source, layout: _Layout, config: dict) -> "tuple[bytes, str]":
    """(the bytes of a source, the reason why it cannot be used). One of them is empty."""
    if isinstance(source, bytes):
        data = source
    elif source.is_dir():
        return b"", "it is a folder"
    elif not source.exists():
        return b"", "it does not exist"
    else:
        try:
            data = source.read_bytes()
        except OSError as exc:
            return b"", f"it cannot be read ({_one_line(exc)})"
    data = data.removeprefix(b"\xef\xbb\xbf")
    try:
        text = data.decode("utf-8")
    except UnicodeDecodeError:
        return b"", "it is not UTF-8 text"
    if not text.strip():
        return b"", "it holds no text"
    if _BEGIN_RE.search(text):
        return b"", "it holds a requirements:begin line"
    if _is_session_design(source, data, layout, config):
        return b"", "it is a design that a session wrote, so pass the person's own text"
    return data, ""


def _in_copy_order(pairs: list) -> list:
    """(kind, ...) tuples as a copy holds them, stable within a kind. A kind that no command writes,
    as a damaged copy can state it, comes first."""
    order = ("item", "design", "request")
    return sorted(pairs, key=lambda pair: order.index(pair[0]) if pair[0] in order else -1)


def _checked_pairs(pairs) -> "list[tuple[str, bytes | Path]]":
    """The sources of one call in the order of the copy: items, designs, requests. When two
    requirements contradict each other, the later one holds, and that must be the typed text."""
    pairs = [(kind, source if isinstance(source, bytes) else Path(source)) for kind, source in pairs]
    kinds = [kind for kind, _source in pairs]
    if not pairs or not set(kinds) <= set(KINDS):
        raise ValueError(f"{len(pairs)} source(s) of the kinds {kinds}")
    return _in_copy_order(pairs)


def _read_sources(pairs, layout: _Layout, config: dict) -> "list[bytes]":
    """The bytes of every source. Refuses when one cannot be used, and names each of them, so the
    next call can go on without them."""
    contents, bad = [], []
    for _kind, source in pairs:
        data, reason = _read_source(source, layout, config)
        contents.append(data)
        if reason:
            bad.append((TYPED_REQUEST if isinstance(source, bytes) else _posix(source), reason))
    if bad:
        names = ", ".join(name for name, _reason in bad)
        message = (f"no source can be used ({names})" if len(bad) == len(pairs) else
                   f"{len(bad)} of {len(pairs)} sources cannot be used ({names}). Run again without them")
        raise CaptureRefused(message, [f"refused source: {name}: {reason}" for name, reason in bad])
    return contents


def _source_name(source, root: Path) -> str:
    """How the copy names a source. A file outside the project gives its name alone, because the
    copy is committed and a full path can hold a user name."""
    if isinstance(source, bytes):
        return TYPED_REQUEST
    path = source.resolve()
    return path.relative_to(root).as_posix() if path.is_relative_to(root) else path.name


def _plans_naming(copy: Path, config: dict) -> "list[Path]":
    """Every Master Plan that names this requirements copy."""
    masters = {*Path(config["_plans_dir"]).rglob(f"*{MASTER_SUFFIX}"), *copy.parent.glob(f"*{MASTER_SUFFIX}")}
    naming = []
    for master in sorted(masters):
        try:
            value = _requirements_value(master.read_text(encoding="utf-8-sig", errors="replace"))
        except OSError as exc:
            raise CaptureRefused(f"{_posix(master)} cannot be read, so its state is unknown: {_one_line(exc)}") from exc
        if value.lower() not in ("", "none") and _named_copy(master.parent, value, config).resolve() == copy.resolve():
            naming.append(master)
    return naming


def _move_aside(path: Path, config: dict, supersede: bool) -> Path:
    """Rename the copy of an unfinished attempt, and return its new path. A plan uses the copy when
    a file of its build stands beside it, or when a Master Plan names it."""
    taken = f"{_posix(path)} already exists with another text"
    if any(next(path.parent.glob(pattern), None) for pattern in PLAN_FILES) or _plans_naming(path, config):
        raise CaptureRefused(f"{taken} and belongs to another plan, so choose another plan name")
    if not supersede:
        raise CaptureRefused(f"{taken} and is an unfinished attempt, so run again with --supersede")
    names = (path.with_name(f"{path.stem}.superseded-{number}.md") for number in itertools.count(1))
    old = next(name for name in names if not os.path.lexists(name))
    try:
        rename_retrying(path, old)
    except OSError as exc:
        raise CaptureRefused(f"could not rename {_posix(path)}: {_one_line(exc)}") from exc
    return old


def _create(path: Path, data: bytes) -> None:
    """Write a new file, or nothing."""
    name, created, written = _posix(path), False, False
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        with open(path, "xb") as handle:  # fails when a copy appeared since the check
            created = True
            handle.write(data)
        written = True
    except OSError as exc:
        if isinstance(exc, FileExistsError) and os.path.lexists(path):
            raise CaptureRefused(f"{name} already exists, because another call wrote it. Run again") from exc
        raise CaptureRefused(f"could not write {name}: {_one_line(exc)}") from exc
    finally:
        if created and not written:
            discard_temp(path)


def _recorded_repos(layout: _Layout, config: dict, repos, folders) -> "tuple[list[tuple[str, Path]], list[str]]":
    """((label, path) per repo to record, notes). `repos` is the whole list when it is given.
    `folders` adds to it, and then the project root is always a part."""
    root = layout.root
    named =list(dict.fromkeys(Path(repo).resolve() for repo in repos)) if repos else _default_repos(config)
    for folder in named:
        if not folder.is_dir():
            raise CaptureRefused(f"{_posix(folder)} is not a folder")
    if folders and root not in named:
        named.insert(0, root)
    found, notes = _find_repos(layout, named, folders or [])
    return [*((_label(folder, root), folder) for folder in named),
            *((layout.label(path), path) for path in found)], notes


def _plain_blocks(kinds: "list[str]", blocks: "list[str]") -> "list[tuple[str, str]]":
    """(kind, text) per block, in the form that two copies are compared in. Git can check a copy
    out with other line ends, and a source without a last line end gets one before a begin line."""
    return [(kind, _LINE_END_RE.sub("\n", block).removesuffix("\n")) for kind, block in zip(kinds, blocks)]


def _held_blocks(text: str) -> "list[tuple[str, str]]":
    return _plain_blocks(_block_kinds(text, _header_kind(_header(text))), _blocks(text))


def _same_copy(path: Path, pairs, contents: "list[bytes]") -> "str | None":
    """The text of the copy at `path` when it holds these sources and no other, else None. An older
    copy can hold the kinds in another order, so only the order within a kind counts."""
    try:
        text = path.read_bytes().decode("utf-8")
    except (OSError, UnicodeDecodeError):
        return None
    wanted = _plain_blocks([kind for kind, _source in pairs], [content.decode("utf-8") for content in contents])
    return text if _in_copy_order(_held_blocks(text)) == wanted else None


def capture(plan_dir, abbrev, kind, sources, config, repos=None, date=None, folders=None,
            supersede=False) -> "tuple[Path | None, list[str]]":
    """Write the requirements copy of a plan. Returns its path and the report lines.

    With `kind` None, `sources` is a list of (kind, source) pairs, and that is the form for a new
    caller. With `kind` one of KINDS, `sources` lists sources of that kind. A source is a path, or
    the bytes of a text that no file holds.

    `repos` lists every repo to record, by default the project root, and the planwise folder when
    it is a repo of its own. `folders` lists what the work will change, and each repository in it is
    recorded too. A copy with the same text stays as it is, and the lines describe it. The path is
    None when the config switches the review off. With `supersede`, the copy of an unfinished
    attempt with another text is renamed. Raises `CaptureRefused` and writes nothing when the copy
    holds another text or an input is unusable.
    """
    pairs = _checked_pairs(sources if kind is None else [(kind, source) for source in sources])
    kinds = [kind for kind, _source in pairs]
    if not _ABBREV_RE.fullmatch(abbrev):
        raise ValueError(f"not an abbreviation: {abbrev!r}")
    if get_release_review(config) == "off":
        return None, [f"skipped: {SWITCHED_OFF}"]
    path = Path(plan_dir) / f"{abbrev}{REQUIREMENTS_SUFFIX}"
    root = _project_root(config)
    layout = _Layout(root)
    contents = _read_sources(pairs, layout, config)
    recorded, notes = _recorded_repos(layout, config, repos, folders)

    body = b""
    for content in contents:
        if body and not body.endswith((b"\n", b"\r")):
            body += b"\n"
        body += f"{BEGIN_LINE}\n".encode() + content
    text = _same_copy(path, pairs, contents) if os.path.lexists(path) else None
    if text is not None:
        verb, bases = "exists", _recorded_bases(_header(text))
        held = [layout.folder(label) for label, _commit, _reason in bases]
        bases = [(label, commit or f"none ({reason})") for label, commit, reason in bases]
        notes += [f"note: the copy holds no base of {label}, so run add-repo" for label, folder in recorded if folder not in held]
    else:
        verb, bases = "wrote", [(label, _commit_at(place)) for label, place in recorded]
        header = ["# Requirements", "", f"**Captured:** {date or _today()}",
                  f"**Kind:** {kinds[0] if len(set(kinds)) == 1 else 'mixed'}",
                  *(f"**Source:** {kind} `{_source_name(source, root)}`" for kind, source in pairs),
                  *(f"**Base commit:** `{label}` {commit}" for label, commit in bases), "", ""]
        text = "\n".join(header) + body.decode("utf-8")
        old, written = _move_aside(path, config, supersede) if os.path.lexists(path) else None, False
        try:
            _create(path, text.encode("utf-8"))
            written = True
        finally:
            if old and not written and not os.path.lexists(path):
                rename_retrying(old, path)
        notes += [f"superseded: {_posix(old)}"] if old else []
    count = len(requirement_items("mixed", text)) if len(set(kinds)) > 1 else len(requirement_items(kinds[0], text))
    lines = [f"{verb}: {_posix(path)}", f"items: {count}", *(f"base: {label} {commit}" for label, commit in bases)]
    lines += [f"note: {_posix(source)} yields no requirement" for (kind, source), content in zip(pairs, contents)
              if kind == "item" and not isinstance(source, bytes) and not requirement_items(kind, content.decode("utf-8"))]
    if not count:
        lines.append("note: no requirement item was found, so the release review will skip")
    return path, lines + notes


# ------------------------------------------- add-request and add-repo


def _read_copy(copy: Path) -> "tuple[list[str], str]":
    """(the header of a copy as line, line end, line, ..., the text from its first begin line)."""
    try:
        text = copy.read_bytes().decode("utf-8")
    except (OSError, UnicodeDecodeError):
        text = ""
    begin = _BEGIN_RE.search(text)
    if begin is None:
        raise CaptureRefused(f"{_posix(copy)} cannot be read as a requirements copy")
    return re.split(f"({_LINE_END_RE.pattern})", text[:begin.start()]), text[begin.start():]


def _write_copy(copy: Path, pieces: "list[str]", blocks: str) -> None:
    try:
        write_text_atomic(copy, "".join(pieces) + blocks)
    except OSError as exc:
        raise CaptureRefused(f"could not write {_posix(copy)}: {_one_line(exc)}") from exc


def _insert_lines(pieces: "list[str]", new: "list[str]", *keys: str) -> None:
    """Put the `new` lines below the last header line of the first of the `keys` that has one, with
    the line end of that line."""
    places = ([i for i in range(0, len(pieces), 2) if pieces[i].startswith(key)] for key in (*keys, "**", ""))
    after = next(found[-1] for found in places if found)
    end = pieces[after + 1] if after + 1 < len(pieces) else "\n"
    pieces[after] += "".join(end + line for line in new)


def add_request(copy, pairs, config, date=None) -> "list[str]":
    """Append the sources that a requirements copy does not hold yet, as (kind, source) pairs like
    those of `capture`. Returns the report lines. Raises `CaptureRefused` and changes nothing when
    the copy cannot be read, a source cannot be used, or the plan has its finished review."""
    copy, pairs = Path(copy), _checked_pairs(pairs)
    pieces, blocks = _read_copy(copy)
    layout = _Layout(_project_root(config))
    contents = _read_sources(pairs, layout, config)
    for master in _plans_naming(copy, config):
        review = master.with_name(master.name.removesuffix(MASTER_SUFFIX) + REVIEW_SUFFIX)
        try:
            finished = _holds_finished_review(review)
        except OSError as exc:
            raise CaptureRefused(f"{_posix(review)} cannot be read: {_one_line(exc)}") from exc
        if finished:
            raise CaptureRefused(f"{_posix(review)} holds a finished review of the plan, so nothing can be added")
    # The later requirement holds. So a source is held already only when the copy ends with it, or
    # with it and the sources before it in this call. A decision that is taken back comes again.
    held = _held_blocks("".join(pieces) + blocks)
    wanted = _plain_blocks([kind for kind, _source in pairs], [content.decode("utf-8") for content in contents])
    known = next(count for count in range(len(wanted), -1, -1) if held[len(held) - count:] == wanted[:count])
    sources, lines, notes = [], [], []
    for (kind, source), content in list(zip(pairs, contents))[known:]:
        block = content.decode("utf-8")
        name = _source_name(source, layout.root)
        sources.append(f"**Source:** {kind} `{name}` (added {date or _today()})")
        blocks += ("" if blocks.endswith(("\n", "\r")) else "\n") + f"{BEGIN_LINE}\n{block}"
        lines.append(f"added: {kind} {name}")
        if not requirement_items(kind, block):
            notes.append(f"note: {name} yields no requirement")
    if not lines:
        return ["nothing to add"]
    _insert_lines(pieces, sources, "**Source:**", "**Kind:**")
    _write_copy(copy, pieces, blocks)
    return lines + notes


def _status_lines(path: Path) -> "list[str]":
    """The first status line of a plan file, as a list of one, or an empty list."""
    lines = path.read_text(encoding="utf-8-sig", errors="replace").splitlines()
    return [match.group(1) for match in map(_STATUS_RE.fullmatch, lines) if match][:1]


def _started(master: Path) -> str:
    """Where a plan says that its work has started, or an empty string.

    Four places can say so: the status of the Master Plan, a row of its session table, the session
    status of a Recovery file, and the status of an orchestration file. One of them is enough,
    because a run updates them one after the other."""
    # Imported here, because only a refresh needs it.
    from check_prior_sprint_outputs import plan_group_files, read_plan_tracking_rows

    states = [(master, status) for status in _status_lines(master)]
    states += [(master, cells[2]) for cells in read_plan_tracking_rows(plan_group_files(master)) or [] if len(cells) > 2]
    for name in ("Recovery", "Orchestration"):
        for path in sorted(master.parent.glob(f"Sprint-*/Session-*/*-{name}.md")):
            states += [(path, status) for status in _status_lines(path)]
    for path, status in states:
        words = re.sub(r"[^A-Z]+", " ", _COMMENT_RE.sub("", status).upper()).strip()
        if not _NOT_STARTED_RE.match(words):
            return f"{path.name}: {_one_line(status)}"
    return ""


def _refuse_started_plan(copy: Path, config: dict) -> None:
    """Refuse to move the bases of a copy when a plan that names it has started."""
    for master in _plans_naming(copy, config):
        try:
            started = _started(master)
        except OSError as exc:
            raise CaptureRefused(f"{_posix(master)} cannot be read, so its state is unknown: {_one_line(exc)}") from exc
        if started:
            raise CaptureRefused(f"the plan {_posix(master)} has started ({started}), so its bases must stay")


@dataclass
class _Base:
    """One base line of a copy that a command works on."""

    line: int
    label: str
    commit: str
    path: Path


def _first_base(base: _Base, captured: str) -> "tuple[str, str]":
    """(the commit for a base that was `none`, a note), or two empty strings when there is still none.

    There was no commit to record at the capture. So a repository whose commits are all from the
    capture date or later was built since then, and the empty tree makes all of it a change. A
    commit from an earlier day shows a repository with a past of its own, such as a clone. Nobody
    knows where the work starts there, so the current commit is the base."""
    commit = _commit_at(base.path)
    if commit.startswith("none ("):
        return "", ""
    near = _near(base.path)
    if commit in EMPTY_TREES:
        return commit, ""
    try:
        if captured and not _git_bytes(near, "log", "HEAD", "--all", "-1", "--format=%H", f"--before={captured} 00:00:00"):
            return _empty_tree(near), ""
    except GitFailed as exc:  # a base that a guess chose would hide work, so the next call tries again
        return "", f"note: {base.label} keeps its base, because {exc}"
    return commit, (f"note: {base.label} holds commits from before the capture, so its base is the current commit, "
                    "and work done before now is not reviewed")


def _correct_labels(layout: _Layout, dead: "list[_Base]", known: "list[Path]", found: "list[Path]") -> "list[str]":
    """Give each `dead` base the label that leads to its folder, and take that folder out of `found`.
    The folder is the one the label leads to from the worktree itself, or the one of the same name
    that the call names. Returns the report lines."""
    lines = []
    for base in dead:
        beside = (layout.root / base.label).resolve()
        paths = _find_repos(layout, known, [beside])[0] if beside.exists() else []
        paths = paths or [path for path in found if path.name == Path(base.label).name]
        if len(paths) == 1:
            base.path, old, base.label = paths[0], base.label, layout.label(paths[0])
            lines.append(f"relabeled: {old} -> {base.label}")
            known.append(base.path)
            found[:] = [path for path in found if path != base.path]
    return lines


def add_repo(copy, folders, config, refresh=False) -> "list[str]":
    """Add the base of each repository in `folders` that a requirements copy lacks, and fill each
    base that is `none` when there is a commit by now. With `refresh`, also move each base to the
    current commit and correct a label that leads nowhere. Returns the report lines. Raises
    `CaptureRefused` and changes nothing when the copy cannot be read or a refresh comes too late."""
    copy = Path(copy)
    pieces, blocks = _read_copy(copy)
    if refresh:
        _refuse_started_plan(copy, config)
    layout = _Layout(_project_root(config))
    captured = next((match.group(1) for piece in pieces if (match := _CAPTURED_RE.fullmatch(piece.strip()))), "")
    bases = [_Base(i, match.group(1), match.group(2) or f"none ({match.group(3)})", layout.folder(match.group(1)))
             for i in range(0, len(pieces), 2) if (match := _BASE_RE.fullmatch(pieces[i].strip()))]
    known = [base.path for base in bases]
    found, notes = _find_repos(layout, known, folders)
    dead = [base for base in bases if not layout.holds(base.path)]
    unborn = [base.path for base in bases if base.commit.startswith("none (")]  # read before a fill changes it
    done, kept = _correct_labels(layout, dead, known, found) if refresh else [], []
    changed = [base for base in dead if layout.holds(base.path)]
    for base in bases:
        empty = base.commit.startswith("none (")
        if not layout.holds(base.path):
            if refresh:
                kept.append(f"note: {base.label} keeps its base, because the folder does not exist")
            elif not empty:  # a planned folder is no lost one
                kept.append(f"note: {base.label} leads to no folder, so the review cannot see it. "
                            "add-repo --refresh --folder corrects it")
            continue
        if refresh:
            commit, note = _commit_at(base.path), ""
            if commit.startswith("none (") and commit != base.commit:  # a base that is lost cannot come back
                commit, note = "", f"note: {base.label} keeps its base, because {commit[len('none ('):-1]}"
        else:
            commit, note = _first_base(base, captured) if empty else ("", "")
        kept += [note] if note else []
        if commit and commit != base.commit:
            done.append(f"moved: {base.label} {base.commit} -> {commit}" if refresh else f"filled: {base.label} {commit}")
            base.commit = commit
            changed.append(base)
    for base in changed:
        pieces[base.line] = f"**Base commit:** `{base.label}` {base.commit}"
    new = []
    for path in found:
        label, commit, note = layout.label(path), "", ""
        if not refresh and any(inner.is_relative_to(path) for inner in unborn):
            # The capture saw a part of this repository, and no repository yet. So the plan may have
            # created it, and the rule of the fill decides.
            commit, note = _first_base(_Base(-1, label, "", path), captured)
            if note and not commit:
                note = f"note: {label} has its current commit as base, and work done before now is not reviewed"
        new.append((label, commit or _commit_at(path)))
        kept += [note] if note else []
    if new:
        _insert_lines(pieces, [f"**Base commit:** `{label}` {commit}" for label, commit in new], "**Base commit:**")
    done += [f"added: {label} {commit}" for label, commit in new]
    if done:
        _write_copy(copy, pieces, blocks)
    return [*(done or ["nothing was missing"]), *kept, *notes]


# ------------------------------------------------------ the plan folder


@dataclass
class _Plan:
    folder: Path
    abbrev: str
    master_text: str

    @property
    def review(self) -> Path:
        return self.folder / f"{self.abbrev}{REVIEW_SUFFIX}"


def _find_plan(path: Path) -> _Plan:
    folder = path.parent if path.is_file() else path
    masters = sorted(folder.glob(f"*{MASTER_SUFFIX}")) if folder.is_dir() else []
    if len(masters) != 1:
        raise UsageError(f"{_posix(path)} holds {len(masters)} Master Plan files, expected 1")
    try:
        text = masters[0].read_text(encoding="utf-8-sig", errors="replace")
    except OSError as exc:
        raise UsageError(f"{_posix(masters[0])} cannot be read: {_one_line(exc)}") from exc
    return _Plan(Path(os.path.abspath(folder)), masters[0].name.removesuffix(MASTER_SUFFIX), text)


def _requirements_value(master_text: str) -> str:
    """The value of the `**Requirements:**` header line, or an empty string. The header ends at
    the first H2 heading, because the text of a plan can quote the line."""
    for line in master_text.splitlines():
        if line.startswith("## "):
            break
        if line.startswith("**Requirements:**"):
            value = _COMMENT_RE.sub("", line.removeprefix("**Requirements:**")).strip().strip("`").strip()
            link = _LINK_RE.fullmatch(value)
            return (link.group(1) if link else value).strip().strip("`").strip()
    return ""


def _named_copy(folder: Path, value: str, config: dict) -> Path:
    """The requirements copy that a Master Plan in `folder` names: from its folder first, then from
    the project root."""
    places = (folder / value, _project_root(config) / value)
    return next((place for place in places if place.is_file()), places[0])


@dataclass
class _Requirements:
    header: "list[str]"
    statement: str
    items: "list[str]"


def _read_requirements(plan: _Plan, config: dict) -> _Requirements:
    """The requirements copy that the Master Plan names. Raises `Skipped` when there is none."""
    value = _requirements_value(plan.master_text)
    if value.lower() in ("", "none"):
        raise Skipped("the Master Plan names no requirements file")
    path = _named_copy(plan.folder, value, config)
    try:
        text = path.read_bytes().decode("utf-8")
    except (OSError, UnicodeDecodeError):
        text = ""
    blocks = _blocks(text)
    if not blocks:
        raise Skipped(f"the requirements file {_posix(path)} cannot be read")
    header = _header(text)
    kind = _header_kind(header)
    items = requirement_items(kind, text)
    if not items:
        raise Skipped("the requirements file holds no requirement")
    statement = "".join(_item_statement(block) if kind == "item" else block
                        for kind, block in zip(_block_kinds(text, kind), blocks))
    return _Requirements(header, statement, items)


def _holds_finished_review(path: Path) -> bool:
    try:
        text = path.read_text(encoding="utf-8", errors="replace")
    except FileNotFoundError:
        return False
    return any(line.startswith("**Counts:**") for line in text.splitlines())


def _is_ours_to_replace(path: Path) -> bool:
    """True for no file, and for a file that holds a skip record and nothing else."""
    if not os.path.lexists(path):
        return True
    return _SKIP_RECORD_RE.fullmatch(path.read_bytes().decode("utf-8", "replace").replace("\r\n", "\n")) is not None


def _record_skip(plan: _Plan, reason: str) -> "list[str]":
    """Write the skip record over nothing or an earlier skip record. Returns the line to print."""
    try:
        if not _is_ours_to_replace(plan.review):
            return [f"record kept: {_posix(plan.review)} is no skip record, so it stays as it is"]
        write_text_atomic(plan.review, f"# Release Review\n\n**Recorded:** {_today()}\n\nskipped: {reason}\n")
    except OSError as exc:
        return [f"record failed: {_one_line(exc)}"]
    return [f"record: {_posix(plan.review)}"]


# -------------------------------------------------------------- packet


@dataclass
class _Compared:
    label: str  # as the requirements copy names the repo
    folder: Path
    base: str
    recorded: str
    changes: "dict[str, str]"  # git's status letter per path, relative to the folder
    hashes: "dict[str, str]"  # what each changed path holds now
    binary: "set[str]"  # the changed paths with no text in the diff
    diff: bytes
    unseen: "dict[str, str]"  # reason per path that no reviewer can judge, nested repos included
    name: str  # the label inside the packet, which holds no absolute path
    scope: str  # `.` for the whole folder, else the one path in it that the label names

    def placed(self, path: str) -> str:
        return path if self.name == "." else f"{self.name}/{path}"

    def shown(self, path: str) -> str:
        return _shown_path(self.placed(path))

    def located(self, path: str) -> str:
        """`path` as a reader outside the packet finds it: from the project root, or absolute."""
        folder = self.label if self.scope == "." else self.label.removesuffix(self.scope).rstrip("/")
        return _shown_path(path if folder == "." else f"{folder}/{path}")

    def base_line(self) -> str:
        note = "" if self.base == self.recorded else f" (merge base of {self.recorded})"
        return f"base: {self.label} {self.base}{note}"


def _recorded_bases(header: "list[str]") -> "list[tuple[str, str, str]]":
    """(label, commit, reason) per base line. The commit is empty when a reason is recorded."""
    bases = []
    for line in header:
        if line.startswith("**Base commit:**"):
            match = _BASE_RE.fullmatch(line)
            bases.append((match.group(1), match.group(2) or "", match.group(3) or "") if match
                         else (line.removeprefix("**Base commit:**").strip(), "", "the line cannot be read"))
    return bases


def _compare_base(folder: Path, recorded: str) -> str:
    """The commit to compare with: the recorded one, or its merge base with HEAD. The empty tree is
    no commit, and it needs none in the repository."""
    if recorded in EMPTY_TREES:
        return recorded
    if _git(folder, "cat-file", "-e", f"{recorded}^{{commit}}").returncode != 0:
        _git_bytes(folder, "rev-parse", "--git-dir")  # a folder with no usable repository fails here
        raise RepoSkipped(f"the base commit {recorded} is not in the repository")
    ancestor = _git(folder, "merge-base", "--is-ancestor", recorded, "HEAD")
    if ancestor.returncode == 0:
        return recorded
    if ancestor.returncode != 1:
        raise GitFailed(_git_error(ancestor))
    shared = _git(folder, "merge-base", recorded, "HEAD")
    if shared.returncode == 1:
        raise RepoSkipped(f"the base commit {recorded} and HEAD share no history")
    if shared.returncode != 0:
        raise GitFailed(_git_error(shared))
    return shared.stdout.decode().split()[0]


def _excluded(folder: Path, config: dict, plan: _Plan, named: "list[Path]") -> "list[str]":
    """The paths that stay out of the diff of `folder`: the planwise files and the other `named`
    repos. The config can place its folders anywhere, and the plan can lie outside them all. When
    the config sits beside the code, only the configured folders and the config file are planwise
    files. The rules that planwise installs are never part of a plan. A named repo inside `folder`
    has its own diff, or its own `repo skipped:` line."""
    planwise = Path(config["_planwise_root"]).resolve()
    hidden = [plan.folder.resolve(), planwise / "config.yaml" if _is_flat(config) else planwise,
              _project_root(config) / ".claude" / "rules" / "planwise",
              *(Path(config[key]).resolve() for key in _FOLDER_KEYS if config.get(key))]
    return [path.relative_to(folder).as_posix() for path in dict.fromkeys((*hidden, *named))
            if path != folder and path.is_relative_to(folder)]


def _at_repo_borders(folder: Path, excluded: "list[str]", index: Path) -> "tuple[list[str], dict[str, str]]":
    """(paths to leave out, reason per nested repo among them that nobody named).

    Git refuses a pathspec that points into a nested repo. So a path inside one leaves out the
    whole repo, and the planwise files in it with it. A path below another one is left to it."""
    listed = [entry.split(b"\t", 1) for entry in _git_bytes(folder, "ls-files", "-s", "-z", index=index).split(b"\0") if entry]
    tracked = {_git_path(path) for mode, path in listed if mode.startswith(b"160000 ")}
    borders, unseen = {}, {}
    for path in excluded:
        parts = path.split("/")
        above = ["/".join(parts[:n]) for n in range(1, len(parts))]
        if any(place in excluded for place in above):
            continue
        border = next((place for place in above if place in tracked or (folder / place / ".git").exists()), None)
        borders[border or path] = None
        # An ignored repo is no part of the change, so nobody misses it.
        if border and (border in tracked or not _is_ignored(folder, border, index)):
            unseen[border] = UNNAMED_REPO
    return list(borders), unseen


def _is_ignored(folder: Path, path: str, index: "Path | None" = None) -> bool:
    return _git(folder, "check-ignore", "-q", "--", path, index=index).returncode == 0


def _packet_name(label: str, folder: Path, root: Path, taken: "set[str]") -> str:
    """The label inside the packet. A repo outside the project goes by its folder name, with a
    number when a file of the project or another repo already has that name."""
    if folder.is_relative_to(root):
        return label
    plain = folder.name or "root"  # the top folder of a drive has no name
    name, number = plain, 2
    while name in taken or (root / name).exists():
        name, number = f"{plain}-{number}", number + 1
    return name


def _clear_flags(folder: Path, index: Path) -> None:
    """Make git look at each flagged file of the index copy. A skip-worktree file that is not on
    disk keeps its flag, because a sparse checkout left it out and nobody deleted it."""
    flagged = [(entry[:1], entry[2:]) for entry in _git_bytes(folder, "ls-files", "-v", "-z", index=index).split(b"\0")]
    assumed = [path for tag, path in flagged if tag.islower()]
    skipped = [path for tag, path in flagged if tag in (b"S", b"s") and os.path.lexists(folder / _git_path(path))]
    for option, paths in (("--no-assume-unchanged", assumed), ("--no-skip-worktree", skipped)):
        if paths:
            _git_bytes(folder, "update-index", option, "-z", "--stdin", index=index, data=b"\0".join(paths) + b"\0")


@dataclass
class _Change:
    changes: "dict[str, str]"  # git's status letter per path
    hashes: "dict[str, str]"
    binary: "set[str]"
    diff: bytes
    unseen: "dict[str, str]"  # reason per path that git skipped, or compared by its commit only


def _content_hash(source: Path, mode: str) -> str:
    """The hash of what a changed path holds now. It only names the paths of an outdated packet, so
    a file that cannot be read stops nothing."""
    if mode == "000000":
        return "deleted"
    if mode == "160000":
        return _head_commit(source)
    digest = hashlib.sha256(mode.encode())
    try:
        if source.is_symlink():
            digest.update(os.fsencode(os.readlink(source)))
        else:
            with open(source, "rb") as handle:
                while chunk := handle.read(1 << 20):
                    digest.update(chunk)
    except OSError:
        return "unreadable"
    return digest.hexdigest()


def _read_change(folder: Path, base: str, name: str, excluded: "list[str]", prefix: str, index: Path,
                 scope: str = ".") -> _Change:
    """The change from `base` to the working tree. `prefix` leads from the repository to `folder`."""
    def left_out(paths) -> "list[str]":
        return [f":(exclude,literal){path}" for path in paths]

    part = "." if scope == "." else f":(literal){scope}"
    errors = ""
    if scope == "." or os.path.lexists(folder / scope):  # `git add` stops at a path that is not there
        # The index copy takes the untracked files, so the real index keeps its bytes. `git add` stops
        # at a pathspec that names an ignored path, and it adds no ignored path anyway.
        sparse = _git(folder, "config", "--type=bool", "core.sparseCheckout").stdout.strip() == b"true"
        added = _git(folder, "add", "--intent-to-add", "--all", *(["--sparse"] if sparse else []), "--", part,
                     *left_out(path for path in excluded if not _is_ignored(folder, path, index)), index=index)
        if added.returncode != 0:
            raise GitFailed(_git_error(added), added.stderr)
        errors = added.stderr
    # Git only warns about a folder that it cannot open, and leaves its files out.
    closed = [match for match in map(_CLOSED_FOLDER_RE.fullmatch, errors.splitlines()) if match]
    unseen = {match.group(1).removeprefix(prefix): f"git cannot open it ({match.group(2)})" for match in closed}
    label = "" if name == "." else f"{name}/"

    def diff(*options: str) -> bytes:
        return _git_bytes(folder, *_DIFF_COMMAND, f"--src-prefix=a/{label}", f"--dst-prefix=b/{label}",
                          *options, base, "--", part, *left_out(excluded), index=index)

    def raw(*options: str) -> "list[tuple[str, str, str]]":
        """(path, mode now, status) per `:<old mode> <new mode> <old> <new> <status>` entry."""
        listed = diff("--raw", "-z", *options).split(b"\0")
        return [(_git_path(path), entry.decode().split()[1], entry.decode().split()[4])
                for entry, path in zip(listed[0::2], listed[1::2])]

    changed = raw()
    unseen.update((path, UNNAMED_REPO) for path, mode, _status in changed if mode == "160000")
    changes = {path: status for path, _mode, status in changed}
    # Work inside a nested repo that has no commit yet is no change of this one, so it starts no
    # review. Nobody reviews it either, so it is named.
    unseen.update((path, DIRTY_REPO) for path, mode, _status in raw("--ignore-submodules=none")
                  if mode == "160000" and path not in changes)
    counted = [entry.split(b"\t", 2) for entry in diff("--numstat", "-z").split(b"\0") if entry]
    return _Change(changes, {path: _content_hash(folder / path, mode) for path, mode, _status in changed},
                   {_git_path(entry[2]) for entry in counted if entry[0] == b"-"}, diff("--patch"), unseen)


def _refused_path(output: str, prefix: str) -> "str | None":
    """The path that made git stop, by its error output, or None when it names none."""
    for line in output.splitlines():
        for pattern in _REFUSED_PATH_RES:
            match = pattern.fullmatch(line.strip())
            if match:
                return match.group(1).removeprefix(prefix) or None
    return None


def _compare(label: str, name: str, folder: Path, scope: str, recorded: str, excluded: "list[str]", index: Path) -> _Compared:
    """The change of one repo from its base to the working tree, untracked files included. With a
    `scope` other than `.`, only that path in `folder` is compared."""
    refused: dict[str, str] = {}
    try:
        base = _compare_base(folder, recorded)
        prefix = _git_path(_git_bytes(folder, "rev-parse", "--show-prefix").rstrip(b"\r\n"))
        real_index = folder / _git_path(_git_bytes(folder, "rev-parse", "--git-path", "index").rstrip(b"\r\n"))
        try:
            if real_index.exists():
                # With its time: git rereads a file whose time is not older than the index. A newer
                # index would hide an edit of the same size made in the second of the last commit.
                shutil.copy2(real_index, index)
        except OSError as exc:
            raise GitFailed(f"the index could not be copied: {_one_line(exc)}") from exc
        _clear_flags(folder, index)
        excluded, unnamed = _at_repo_borders(folder, excluded, index)
        while True:  # one path that git cannot take must not cancel the review of the others
            try:
                change = _read_change(folder, base, name, [*excluded, *refused], prefix, index, scope)
                break
            except GitFailed as exc:
                path = _refused_path(exc.output, prefix)
                if path is None or path in refused or len(refused) >= NESTED_LIMIT:
                    raise
                refused[path] = UNBORN_REPO if _UNBORN_RE.fullmatch(str(exc)) else f"git cannot take it ({exc})"
    except GitFailed as exc:
        raise RepoSkipped(f"git failed: {exc}") from exc
    unseen = {**unnamed, **refused, **change.unseen}
    return _Compared(label, folder, base, recorded, change.changes, change.hashes, change.binary, change.diff, unseen, name, scope)


def _scope(path: Path, layout: _Layout) -> "tuple[Path, str]":
    """(the folder to run git in, the part of it that `path` stands for).

    A label can name one file of a larger repository, or a folder of it that is planned or that the
    work deleted. Git then runs in the nearest folder that exists. In the project itself, and in
    another repository, a folder that is not there is a loss that the review must name."""
    if path.is_dir():
        return path, "."
    near = _near(path)
    if near is None or path.is_relative_to(layout.root) or not layout.shares(path):
        raise RepoSkipped("the folder does not exist")
    return near, path.relative_to(near).as_posix()


def _compare_all(header: "list[str]", config: dict, plan: _Plan) -> "tuple[list[_Compared], list[tuple[str, str, str]]]":
    """The compared repos, and (label, packet label, reason) for each one that was skipped."""
    root, compared, skipped = _project_root(config), [], []
    bases = _recorded_bases(header)
    taken = {label for label, _commit, _reason in bases}
    layout = _Layout(root)
    folders = [layout.folder(label) for label, _commit, _reason in bases]
    try:
        scratch = tempfile.TemporaryDirectory(prefix="planwise-index-", ignore_cleanup_errors=True)
    except OSError as exc:  # the packet folder needs the same temporary folder
        raise Skipped(f"the packet folder could not be written: {_one_line(exc)}") from exc
    with scratch as indexes:
        for number, (label, commit, reason) in enumerate(bases):
            path = folders[number]
            name = _packet_name(label, path, root, taken)
            try:
                if not commit:
                    raise RepoSkipped(f"no base commit was recorded ({reason})")
                folder, scope = _scope(path, layout)
                if folder == Path(config["_planwise_root"]).resolve() != root:
                    raise RepoSkipped("it holds planwise files only")
                if scope != ".":  # its files stand below the folder that holds the path
                    name = _packet_name(label, folder, root, taken)
                excluded = _excluded(folder, config, plan, [other for other in folders if other != path])
                compared.append(_compare(label, name, folder, scope, commit, excluded, Path(indexes) / f"index-{number}"))
            except RepoSkipped as exc:
                skipped.append((label, name, str(exc)))
            taken.add(name)
    return compared, skipped


def _copy_changed(repo: _Compared, packet_folder: Path) -> "list[str]":
    """Copy each changed file as it is now, and the base version of each binary one. Returns one
    line per file that could not be copied, and one per file with no text in the diff."""
    lines = []
    for path, status in repo.changes.items():
        shown, source = repo.shown(path), repo.folder / path
        if path in repo.unseen:
            continue  # a nested repo, which has its own line
        try:
            if status != "D":
                target = packet_folder / "files" / repo.placed(path)
                target.parent.mkdir(parents=True, exist_ok=True)
                if source.is_symlink():  # as git stores a link: the text of its target
                    target.write_bytes(os.fsencode(os.readlink(source)))
                else:
                    shutil.copyfile(source, target)
            if path in repo.binary and status != "A":
                target = packet_folder / BASE_FOLDER / repo.placed(path)
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_bytes(_git_bytes(repo.folder, "cat-file", "blob", f"{repo.base}:./{path}"))
        except (OSError, GitFailed) as exc:
            lines.append(f"not copied: {shown}: {_one_line(exc)}")
            continue
        if path in repo.binary:
            where = {"A": f", and it is new, so read files/{shown}",
                     "D": f", and it is deleted, so read {BASE_FOLDER}/{shown}"}
            both = f", so compare files/{shown} with {BASE_FOLDER}/{shown}"
            lines.append(f"no text diff: {shown}: git reads it as binary{where.get(status, both)}")
    return lines


def _change_hash(compared: "list[_Compared]") -> str:
    """The hash of `candidate.diff`. A binary file is part of it, by the object names in its header."""
    return hashlib.sha256(b"".join(repo.diff for repo in compared)).hexdigest()


def _file_hashes(compared: "list[_Compared]") -> "dict[str, str]":
    return {repo.shown(path): value for repo in compared for path, value in repo.hashes.items()}


def _write_packet(plan: _Plan, requirements: _Requirements, compared, skipped) -> "tuple[Path, list[str]]":
    """Create the packet folder. Returns it with the lines about files that were not copied."""
    try:
        folder = Path(tempfile.mkdtemp(prefix=PACKET_PREFIX)).resolve()
    except OSError as exc:
        raise Skipped(f"the packet folder could not be written: {_one_line(exc)}") from exc
    finished = False
    try:
        manifest = {
            "schema_version": SCHEMA_VERSION,
            "items": len(requirements.items),
            "binding_sha256": _binding(plan.abbrev, requirements.items),
            "change_sha256": _change_hash(compared),
            "files": [repo.shown(path) for repo in compared for path in repo.changes],
            "file_hashes": _file_hashes(compared),
            "binary_files": [repo.shown(path) for repo in compared for path in repo.changes if path in repo.binary],
            "bases": [{"label": repo.name, "commit": repo.base, "recorded": repo.recorded} for repo in compared],
            "skipped_repos": [
                *({"label": name, "reason": reason} for _label, name, reason in skipped),
                *({"label": repo.shown(path), "reason": reason} for repo in compared for path, reason in repo.unseen.items())],
        }
        for name, text in (("task-statement.txt", requirements.statement), ("items.txt", _numbered(requirements.items)),
                           ("packet.json", json.dumps(manifest, indent=2, ensure_ascii=False) + "\n")):
            (folder / name).write_bytes(text.encode("utf-8"))
        (folder / "candidate.diff").write_bytes(b"".join(repo.diff for repo in compared))
        (folder / "files").mkdir()
        failed = [line for repo in compared for line in _copy_changed(repo, folder)]
        finished = True
    except OSError as exc:
        raise Skipped(f"the packet folder could not be written: {_one_line(exc)}") from exc
    finally:
        if not finished:
            shutil.rmtree(folder, ignore_errors=True)
    return folder, failed


def _build_packet(plan: _Plan, config: dict, notes: "list[str]") -> "list[str]":
    """The report lines of a packet. Raises `Skipped`. `notes` takes the lines about what was not compared."""
    if get_release_review(config) == "off":
        raise Skipped(SWITCHED_OFF)
    try:
        finished = _holds_finished_review(plan.review)
    except OSError:  # the record step meets the same error and prints it
        finished = False
    if finished:
        raise Skipped(f"{_posix(plan.review)} holds a finished review. Delete it to run the review again")
    requirements = _read_requirements(plan, config)
    compared, skipped = _compare_all(requirements.header, config, plan)
    notes += [f"repo skipped: {label}: {reason}" for label, _name, reason in skipped]
    notes += [f"not copied: {repo.shown(path)}: {reason}" for repo in compared for path, reason in repo.unseen.items()]
    if not compared:
        reasons = "; ".join(f"{label}: {reason}" for label, _name, reason in skipped)
        raise Skipped(f"no repo could be compared: {reasons or 'the requirements file records no base commit'}")
    count = sum(len(repo.changes) for repo in compared)
    if not count:
        raise Skipped("the diff is empty" + (f" ({'; '.join(notes)})" if notes else ""))
    try:
        temporary = Path(tempfile.gettempdir()).resolve()
    except OSError as exc:
        raise Skipped(f"the packet folder could not be written: {_one_line(exc)}") from exc
    if any(temporary.is_relative_to(top) for top in (_project_root(config), *(repo.folder / repo.scope for repo in compared))):
        raise Skipped(f"the temporary folder {_posix(temporary)} is inside the project")
    folder, failed = _write_packet(plan, requirements, compared, skipped)
    return [f"packet: {_posix(folder)}", f"items: {len(requirements.items)}", f"files: {count}",
            *(repo.base_line() for repo in compared), *notes, *failed]


def packet(plan: _Plan, config: dict) -> int:
    notes: list[str] = []
    try:
        lines = _build_packet(plan, config, notes)
    except Skipped as exc:
        for line in (*notes, f"skipped: {exc}", *_record_skip(plan, str(exc))):
            print(line)
        return SKIPPED
    for line in lines:
        print(line)
    return DONE


# --------------------------------------------------------------- check


@dataclass
class _Row:
    cells: "list[str]"
    number: "int | None"  # None when the first cell names no requirement

    @property
    def verdict(self) -> str:
        return self.cells[2].strip("*` ")


def _is_empty(cell: str) -> bool:
    """True for a cell that names nothing: no letter and no digit, or `none` or `n/a` in any marks."""
    return re.sub(r"\A[\W_]+|[\W_]+\Z", "", cell).lower() in ("", "none", "n/a")


def _verdict_rows(text: str, count: int) -> "tuple[list[_Row], int]":
    """The verdict rows of the whole report outside fences, and the number of verdict tables.

    Every row of a table with the report header is one. Elsewhere, a row with a verdict in its
    third cell is one too, so a second verdict on a requirement cannot hide in the text."""
    lines = _LINE_END_RE.split(text)
    fenced, wanted = _fenced(lines), split_row_cells(REPORT_HEADER)
    rows, tables, header = [], 0, None
    for i, line in enumerate(lines):
        if i in fenced or "|" not in line:
            header = None
            continue
        cells = split_row_cells(line)
        if cells == wanted:
            tables, header = tables + 1, i
            continue
        if header == i - 1 and all(_SEPARATOR_CELL_RE.fullmatch(cell) for cell in cells):
            continue
        if header is None and not (len(cells) > 2 and cells[2].strip("*` ") in VERDICTS):
            continue
        first = re.fullmatch(r"#?([0-9]{1,9})\.?", cells[0].strip("*` ")) if cells else None
        number = int(first.group(1)) if first else 0
        rows.append(_Row(cells, number if 1 <= number <= count else None))
    return rows, tables


def _match_file(name: str, files: "set[str]") -> "str | None":
    """The changed file that `name` means, or None. The path as written comes first."""
    name = name.strip()
    if name in files:
        return name
    name = name.strip("` ").replace("\\", "/")
    for path in (name, re.sub(r":[0-9]+(?:-[0-9]+)?\Z", "", name).rstrip("`")):
        for choice in (path, re.sub(r"\A(?:a|b|files|base)/", "", path)):
            if choice in files:
                return choice
    return None


def _named_files(cell: str, files: "set[str]") -> "list[tuple[str, str | None]]":
    """(name as written without code marks, the changed file or None) per name in a File cell."""
    whole = _match_file(cell, files)
    names = [cell] if whole else [name for name in cell.split(",") if name.strip("` ")]
    return [(name.strip("` "), _match_file(name, files)) for name in names]


def _named_labels(text: str, labels) -> "list[str]":
    """The `labels` that `text` names as whole names. `kit` is not in `toolkit`, `kit.py` or
    `vendor/kit`. The label `.` counts in code marks only, because a full stop is no name."""
    found = []
    for label in sorted(labels, key=len, reverse=True):  # `vendor/kit` first, so `vendor` is not in it
        pattern = r"`\.`" if label == "." else rf"(?<![\w./\\-]){re.escape(label)}(?![\w-]|\.\w)"
        text, count = re.subn(pattern, " ", text)
        if count:
            found.append(label)
    return found


def _not_reviewed_in(row: _Row, labels) -> "list[str]":
    """The labels that let a PARTIAL row name no file: it points at a repo the packet lacks."""
    return _named_labels(row.cells[5], labels) if row.verdict == "PARTIAL" and _is_empty(row.cells[3]) else []


def _row_defects(row: _Row, files: "set[str]", labels) -> "list[str]":
    defects = []
    if row.number is None:
        defects.append(f'row "{row.cells[0] if row.cells else ""}" names no requirement')
    if len(row.cells) != 6:
        return [*defects, f'row "{row.cells[0] if row.cells else ""}" has {len(row.cells)} cells, expected 6']
    if row.number is None:
        return defects
    verdict, where = row.verdict, f"requirement {row.number}"
    if verdict not in VERDICTS:
        return [f'{where}: unknown verdict "{row.cells[2]}"']
    if verdict in ("DONE", "PARTIAL") and not _not_reviewed_in(row, labels):
        named = [] if _is_empty(row.cells[3]) else _named_files(row.cells[3], files)
        if not named:
            defects.append(f"{where}: {verdict} names no file")
        if _is_empty(row.cells[4]):
            defects.append(f"{where}: {verdict} names no function")
        defects += [f"{where}: {name} is not in the diff" for name, found in named if found is None]
    if verdict in GAPS and _is_empty(row.cells[5]):
        defects.append(f"{where}: {verdict} states no difference")
    if verdict == "N/A" and _is_empty(row.cells[5]):
        defects.append(f"{where}: N/A states no reason")
    return defects


def _report_defects(rows: "list[_Row]", count: int, files: "set[str]", labels) -> "list[str]":
    defects = []
    for number in range(1, count + 1):
        found = sum(row.number == number for row in rows)
        if found == 0:
            defects.append(f"requirement {number} has no row")
        elif found > 1:
            defects.append(f"requirement {number} has {found} rows")
    defects += [defect for row in rows for defect in _row_defects(row, files, labels)]
    if rows and all(len(row.cells) == 6 and row.verdict == "N/A" for row in rows):
        defects.append("every requirement is N/A")
    return defects


def _block(label: str, claim: str, paths: str, acceptance: str, source: str) -> "list[str]":
    return [f"- label: {label}", "  class: bug", f"  claim: {claim}", f"  paths: {paths}",
            f"  acceptance: {acceptance}", f"  source: {source}", "  blocks-session: no"]


@dataclass
class _Places:
    """Where a reader outside the packet finds what the packet names."""

    files: "dict[str, str]"  # the changed files
    skipped: "dict[str, str]"  # the labels of `skipped_repos`


def _candidate_lines(rows: "list[_Row]", items: "list[str]", places: _Places, slots: int, source: str) -> "list[str]":
    """The `candidates:` line and the blocks. Every gap is in one block when there is a slot."""
    def skipped(row: _Row) -> "list[str]":
        return [places.skipped[label] for label in _not_reviewed_in(row, places.skipped)]

    def paths(*of_rows: _Row) -> str:
        found = []
        for row in of_rows:
            named = [] if _is_empty(row.cells[3]) else _named_files(row.cells[3], set(places.files))
            found += [places.files[match] if match else name for name, match in named] + skipped(row)
        return ", ".join(dict.fromkeys(found)) or "none"

    def claim(row: _Row) -> str:
        note = f" (not reviewed in {', '.join(skipped(row))})" if skipped(row) else ""
        return f"Requirement {row.number} is {row.verdict}: {row.cells[5]}{note}"

    gaps = sorted((row for row in rows if row.verdict in GAPS), key=lambda row: row.number)
    slots, source = max(slots, 0), _one_line(source)
    if gaps and not slots:
        return [f"candidates: 0 ({len(gaps)} gaps, no free slot)"]
    single = gaps if len(gaps) <= slots else gaps[:slots - 1]
    rest = gaps[len(single):]
    lines = [f"candidates: {len(single) + bool(rest)} ({len(gaps)} gaps)"]
    for row in single:
        lines += _block(f"release-review-requirement-{row.number}", claim(row), paths(row),
                        f"(1) Requirement {row.number} holds: {items[row.number - 1]}", source)
    if rest:
        lines += _block(f"release-review-remaining-{len(rest)}", "; ".join(map(claim, rest)), paths(*rest),
                        " ".join(f"({n}) Requirement {row.number} holds: {items[row.number - 1]}"
                                 for n, row in enumerate(rest, start=1)), source)
    return lines


@dataclass
class _Manifest:
    binding: str
    change: str
    files: "set[str]"
    hashes: "dict[str, str]"
    skipped: "dict[str, str]"  # reason per repo or path that was not reviewed


def _read_manifest(folder: Path) -> "_Manifest | None":
    """The packet's own record, or None when it cannot be used. A path that names no packet folder
    is an error of the caller."""
    if not (Path(os.path.abspath(folder)).name.startswith(PACKET_PREFIX) and folder.is_dir()):
        raise UsageError(f"{_posix(folder)} is not a packet folder")
    try:
        manifest = json.loads((folder / "packet.json").read_text(encoding="utf-8"))
        return _Manifest(manifest["binding_sha256"], manifest["change_sha256"], set(manifest["files"]),
                         dict(manifest["file_hashes"]), {repo["label"]: repo["reason"] for repo in manifest["skipped_repos"]})
    except (OSError, ValueError, TypeError, KeyError):
        return None


def _change_defect(manifest: _Manifest, compared: "list[_Compared]", skipped: "list[tuple[str, str, str]]") -> str:
    """How the change of today differs from the one in the packet, or an empty string.

    A repo or a path that only git failed to read today is no other change. The packet stays good,
    and the comparison can succeed a moment later."""
    outdated = "the change is not the one that the packet holds, so build a new packet"
    same = manifest.change == _change_hash(compared)
    lost = [(label, reason) for label, name, reason in skipped if name not in manifest.skipped]
    failed = [f"{label}: {reason}" for label, reason in lost if reason.startswith("git failed: ")]
    if not same:
        failed += [f"{repo.shown(path)}: {reason}" for repo in compared for path, reason in repo.unseen.items()
                   if reason.startswith("git cannot ") and repo.shown(path) not in manifest.skipped]
    if failed:
        return f"the change could not be compared again ({'; '.join(failed)}), so run check again on the same packet"
    if lost:
        return f"{outdated} ({'; '.join(f'{label}: {reason}' for label, reason in lost)})"
    if same:
        return ""
    now = _file_hashes(compared)
    paths = sorted(path for path in now.keys() | manifest.hashes.keys() if now.get(path) != manifest.hashes.get(path))
    more = f" and {len(paths) - SHOWN_PATHS} more" if len(paths) > SHOWN_PATHS else ""
    return outdated + (f" (different now: {', '.join(paths[:SHOWN_PATHS])}{more})" if paths else "")


def _packet_defect(plan: _Plan, config: dict, folder: Path, manifest: "_Manifest | None",
                   requirements: _Requirements) -> "tuple[str, _Places]":
    """Why the packet does not belong here, or an empty string, and the places of what it names.
    It compares the change again, because a report on an older change answers another question."""
    places = _Places({}, {})
    if manifest is None:
        return f"the packet {_posix(folder)} cannot be used, so build a new packet", places
    if manifest.binding != _binding(plan.abbrev, requirements.items):
        return "the packet was built for another plan or for other requirements", places
    try:
        compared, skipped = _compare_all(requirements.header, config, plan)
    except Skipped as exc:
        return f"the change could not be compared again ({exc}), so run check again on the same packet", places
    places.files = {repo.shown(path): repo.located(path) for repo in compared for path in repo.changes}
    now = {name: label for label, name, _reason in skipped}
    now.update((repo.shown(path), repo.located(path)) for repo in compared for path in repo.unseen)
    places.skipped = {label: now.get(label, label) for label in manifest.skipped}
    return _change_defect(manifest, compared, skipped), places


def _review_defects(manifest: _Manifest, count: int, report: "bytes | None") -> "tuple[list[str], list[_Row]]":
    """The defects of a report on `count` requirements, and its verdict rows."""
    if report is None:
        return ["the reviewer wrote no report"], []
    rows, tables = _verdict_rows(report.decode("utf-8-sig", errors="replace"), count)
    if not tables:
        return ["the report holds no verdict table"], []
    several = [f"the report holds {tables} verdict tables"] if tables > 1 else []
    return several + _report_defects(rows, count, manifest.files, manifest.skipped), rows


def _write_bytes_atomic(path: Path, data: bytes) -> None:
    """`write_text_atomic` for bytes: the report can hold any encoding and any line end."""
    partial = path.with_name(f"{path.name}.{os.urandom(6).hex()}.tmp")
    replaced = False
    try:
        partial.write_bytes(data)
        replace_retrying(partial, path)
        replaced = True
    finally:
        if not replaced:
            discard_temp(partial)


def check(plan: _Plan, config: dict, folder: Path, source: str, slots: int) -> int:
    manifest = _read_manifest(folder)
    try:
        requirements = _read_requirements(plan, config)
    except Skipped as exc:
        raise UsageError(str(exc)) from exc
    try:
        report = (folder / REPORT_NAME).read_bytes()
    except OSError:
        report = None
    items = requirements.items
    blocked, places = _packet_defect(plan, config, folder, manifest, requirements)
    defects, rows = ([blocked], []) if blocked else _review_defects(manifest, len(items), report)
    if defects:
        for defect in defects:
            print(f"refused: {defect}")
        more = f" (+{len(defects) - 1} more)" if len(defects) > 1 else ""
        for line in _record_skip(plan, f"the review was refused: {defects[0]}{more}"):
            print(line)
        return BLOCKED if blocked else REFUSED

    tally = ", ".join(f"{verdict} {sum(row.verdict == verdict for row in rows)}" for verdict in VERDICTS)
    counts = f"{tally} ({len(items)} requirements)"
    not_reviewed = "; ".join(f"{label}: {reason}" for label, reason in manifest.skipped.items()) or "none"
    header = (f"# Release Review\n\n**Reviewed:** {_today()}\n**Counts:** {counts}\n**Packet:** {_posix(folder)}\n"
              f"**Repos not reviewed:** {not_reviewed}\n\n---\n\n")
    try:
        if not _is_ours_to_replace(plan.review):
            print(f"refused: {_posix(plan.review)} is no skip record, so the review is not filed over it")
            return BLOCKED
        _write_bytes_atomic(plan.review, header.encode("utf-8") + report)
    except OSError as exc:
        print(f"refused: could not write {_posix(plan.review)}: {_one_line(exc)}")
        return BLOCKED
    for line in (f"counts: {counts}", f"report: {_posix(plan.review)}",
                 *_candidate_lines(rows, items, places, slots, source)):
        print(line)
    return DONE


# ----------------------------------------------------------------- CLI


def _abbreviation(value: str) -> str:
    if not _ABBREV_RE.fullmatch(value):
        raise argparse.ArgumentTypeError(f"{value!r} is not 2 to 6 of A-Z and 0-9, letter first")
    return value


class _AddSource(argparse.Action):
    """Collects the source flags of every kind in one list, in the order of the command line."""

    def __call__(self, parser, namespace, values, option_string=None):
        namespace.sources = [*(namespace.sources or []), (self.const, values)]


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        allow_abbrev=False, description="Freeze the requirements of a plan, and review the finished work against them.")
    commands = parser.add_subparsers(dest="command", required=True)

    def command(name: str, text: str) -> argparse.ArgumentParser:
        sub = commands.add_parser(name, help=text, description=text, allow_abbrev=False)
        sub.add_argument("--config", type=Path, default=None, metavar="PATH",
                         help="The planwise config.yaml (default: search up from the working directory).")
        return sub

    def add_source_flags(sub: argparse.ArgumentParser) -> None:
        for kind, text in (("request", "The request as the person typed it. `-` reads standard input."),
                           ("design", "A design that the person wrote or handed over."),
                           ("item", "A resolved backlog item.")):
            sub.add_argument(f"--{kind}-file", type=Path, action=_AddSource, const=kind, dest="sources", metavar="FILE",
                             help=f"{text} Repeatable, and every source flag can be combined.")

    sub = command("capture", "Write the requirements copy of a plan. Never overwrites one.")
    sub.add_argument("--plan-dir", type=Path, required=True, metavar="DIR", help="The plan folder.")
    sub.add_argument("--abbrev", type=_abbreviation, required=True, metavar="ABC", help="The plan abbreviation.")
    add_source_flags(sub)
    sub.add_argument("--supersede", action="store_true",
                     help="Rename the copy of an unfinished attempt with another text, and write a new one.")
    sub.add_argument("--folder", type=Path, action="append", metavar="DIR",
                     help="A folder or file that the work will change, existing or not. Its repository is recorded. Repeatable.")
    sub.add_argument("--repo", type=Path, action="append", metavar="DIR",
                     help="A repo the plan changes. Repeatable, and then the whole list (default: the project root).")

    sub = command("add-request", "Append what the person asks for later to a requirements copy.")
    sub.add_argument("--copy", type=Path, required=True, metavar="PATH", help="The requirements copy.")
    add_source_flags(sub)

    sub = command("add-repo","Add the base of each repository that a requirements copy lacks.")
    sub.add_argument("--copy", type=Path, required=True, metavar="PATH", help="The requirements copy.")
    sub.add_argument("--folder", type=Path, action="append", metavar="DIR",
                     help="A folder or file that the work will change, existing or not. Repeatable.")
    sub.add_argument("--refresh", action="store_true",
                     help="Also move each base to the current commit. Refused once a session of the plan has started.")

    sub = command("packet", "Build the folder that the reviewer reads.")
    sub.add_argument("--plan", type=Path, required=True, metavar="PATH", help="The plan folder or its Master Plan.")

    sub = command("check", "Check the review report, file it in the plan folder and print its gaps.")
    sub.add_argument("--plan", type=Path, required=True, metavar="PATH", help="The plan folder or its Master Plan.")
    sub.add_argument("--packet", type=Path, required=True, metavar="DIR", help="The folder that packet printed.")
    sub.add_argument("--source", required=True, metavar="TEXT", help="The source line of each candidate block.")
    sub.add_argument("--free-slots", type=int, default=DEFAULT_FREE_SLOTS, metavar="N",
                     help="How many items the session may still file (default: %(default)s).")
    return parser


def _given_sources(args) -> "list[tuple[str, bytes | Path]]":
    if not args.sources:
        raise UsageError("no source is named, so pass --request-file, --design-file or --item-file")
    typed = [kind for kind, path in args.sources if str(path) == "-"]
    if typed not in ([], ["request"]):
        raise UsageError("`-` stands for one typed request, so pass it once, with --request-file")
    return [(kind, sys.stdin.buffer.read() if str(path) == "-" else path) for kind, path in args.sources]


def _run_capture(args, config: dict) -> int:
    path, lines = capture(args.plan_dir, args.abbrev, None, _given_sources(args), config, repos=args.repo,
                          folders=args.folder, supersede=args.supersede)
    for line in lines:
        print(line)
    return SKIPPED if path is None else DONE


def _run_add_request(args, config: dict) -> int:
    for line in add_request(args.copy, _given_sources(args), config):
        print(line)
    return DONE


def _run_add_repo(args, config: dict) -> int:
    if not args.folder and not args.refresh:
        raise UsageError("nothing to add is named, so pass --folder or --refresh")
    for line in add_repo(args.copy, args.folder or [], config, refresh=args.refresh):
        print(line)
    return DONE


def _fix_stdout() -> None:
    encoding = getattr(sys.stdout, "encoding", None)
    if encoding and encoding.lower() != "utf-8" and hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")


def main() -> int:
    _fix_stdout()
    args = _parser().parse_args()
    try:
        config = load_config(config_path=args.config) if args.config else load_config()
    except CONFIG_READ_ERRORS as exc:
        reason = "no planwise config was found or read" if isinstance(exc, SystemExit) else _one_line(exc)
        print(f"error: {reason}")
        return USAGE
    try:
        if args.command == "capture":
            return _run_capture(args, config)
        if args.command == "add-request":
            return _run_add_request(args, config)
        if args.command == "add-repo":
            return _run_add_repo(args, config)
        plan = _find_plan(args.plan)
        if args.command == "packet":
            return packet(plan, config)
        return check(plan, config, args.packet, args.source, args.free_slots)
    except CaptureRefused as exc:
        for line in (*exc.details, f"refused: {exc}"):
            print(line)
        return REFUSED
    except UsageError as exc:
        print(f"error: {exc}")
        return USAGE


if __name__ == "__main__":
    sys.exit(main())
