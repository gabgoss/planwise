"""The checks of `plan_checks.py` on code that a plan prescribes.

`text-code` reads each `new` of a change in a code file, and each code block with a language that stands below a step of a task file. It puts the text into
the target file in memory and warns of three faults:

1. A name that neither the block nor its target defines. A built-in, an import, an attribute behind a dot and a name in another change of the file count as defined.
2. An import or a local variable that the result never uses. The imports of an `__init__.py` and of a file that holds only imports serve other files, so they pass.
3. A text that the parser of its language refuses. Python, JSON and TOML have a parser in the standard library, TOML from Python 3.11 on. For another language the
   check compares the names only, and its message says so. No program starts.

The target function of a block is the one that the change names in `home`, `after`, `old` or `new`, or the text above the block in code marks. Without one, each
name that any function of the target file binds counts as defined.

Functions:

* `python_faults(text, held)`: [(line in the text, message)] of Python code. `held` is a `Target`.
* `other_names(text, target)`: the names of code in another language that neither text holds.
* `blocks_of(plan)`: [`Block`] for each text that a pending task tells the runner to write.

What it cannot see: a regular expression between slashes outside of JavaScript, TypeScript and Ruby, a block without a language, a block in a quote or a callout, a block that the text above marks as faulty or as the code of today, a name in a target that nobody made
yet, a name that a star import brings, a name around loose statements for a new file or in a shortened block, and an unused variable outside of a function.
"""

from __future__ import annotations

import sys

sys.dont_write_bytecode = True  # an installed plugin must not grow scripts/__pycache__

import ast
import builtins
import functools
import json
import re
import symtable
import textwrap
import warnings
from collections import namedtuple

from lint_verification_gates import SEVERITY_WARNING
from plan_texts import sample, words

# `place` is the `file` and `line` of the first line of the text. `change` is None for a block of the task file, and `above` the line above it.
Block = namedtuple("Block", "text language key base field place session name change above step change_rows up")
# What surrounds a Python text: the whole file with the text in it and its first and last line there, or None, and else the names that count as defined.
# `exports` says that other files read the imports of this one, as they do with an `__init__.py`.
Target = namedtuple("Target", "whole first last names more exports", defaults=(False,))

LANGUAGES = {"python": (".py", ".pyi"), "json": (".json",), "toml": (".toml",), "JavaScript": (".js", ".mjs", ".cjs", ".jsx"), "TypeScript": (".ts", ".mts", ".cts", ".tsx"),
             "Go": (".go",), "Rust": (".rs",), "Java": (".java",), "Kotlin": (".kt",), "C#": (".cs",), "C": (".c", ".h"), "C++": (".cpp", ".cc", ".hpp"), "Ruby": (".rb",),
             "PHP": (".php",), "Swift": (".swift",)}
TAGS = {"python": "python", "python3": "python", "py": "python", "json": "json", "toml": "toml", "js": "JavaScript", "javascript": "JavaScript", "jsx": "JavaScript", "mjs": "JavaScript",
        "ts": "TypeScript", "typescript": "TypeScript", "tsx": "TypeScript", "go": "Go", "golang": "Go", "rust": "Rust", "rs": "Rust", "java": "Java", "kotlin": "Kotlin", "kt": "Kotlin",
        "csharp": "C#", "cs": "C#", "c": "C", "cpp": "C++", "c++": "C++", "ruby": "Ruby", "rb": "Ruby", "php": "PHP", "swift": "Swift"}
FAMILY = {"JavaScript": "script", "TypeScript": "script"}
FAULTY_RE = words("wrong", "bad", "fails", "fail", "failing", "faulty", "broken", "incorrect", "invalid", "refused", "never", "do not", "don't", "must not", "not like", "today",
                  "before", "old", "current", "currently", "instead of", "replaces", "replace", "remove", "delete", "reads now", "output", "prints")
# A piece that continues a statement in front of it, so nobody can parse it alone.
# A place in angle brackets, which holds words for the runner.
SLOT_RE = re.compile(r"<[A-Za-z][^<>\n]*\s[^<>\n]*>")
# A line that stands for left out code.
SHORTENED_RE = re.compile(r"^\s*(?:#|//)?\s*(?:\.\.\.|\u2026)", re.MULTILINE)
PIECE_RE = re.compile(r"\s*(?:elif\b|else\b|except\b|finally\b|case\b|[)\]},.:])")
STATEMENT_RE = re.compile(r"\s*(?:return\b|raise\b|assert\b|import\s+\w|from\s+[\w.]+\s+import\b|del\s|yield\b|[A-Za-z_][\w.]*(?:\[[^\]]*\])?(?:\s*:\s*[^=]+)?\s*(?:[-+*/|&%^]|//|\*\*)?=(?!=))")
OPENS_RE = re.compile(r"\s*(?:async\s+)?(?:def|class)\s+(\w+)")
CALLED_RE = re.compile(r"\s*(?:(?:async\s+)?(?:def|function|class)\s+)?([A-Za-z_][\w.]*)\s*(?:\([^\n]*\))?\s*:?\s*")
BUILTINS = frozenset(dir(builtins)) | {"__file__", "__name__", "__doc__", "__package__", "__spec__", "__path__", "__class__", "__module__", "__qualname__", "__annotations__",
                                       "__builtins__", "reveal_type"}
IDENTIFIER_RE = re.compile(r"[^\W\d]\w*")
STEP_RE = re.compile(r"(\d+)\.\s")


# ---- Python

def _parsed(text):
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        return ast.parse(text)


def _refusal(text):
    """(line, message) of the parser, or None."""
    try:
        _parsed(text)
    except SyntaxError as exc:
        return exc.lineno or 1, exc.msg
    except (ValueError, RecursionError, MemoryError) as exc:
        return 1, str(exc) or type(exc).__name__
    return None


def _scopes(table):
    yield table
    for below in table.get_children():
        yield from _scopes(below)


def _undefined(text):
    """The names that no scope of a Python text defines. A star import can bring each name, so it gives none."""
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("ignore")
            top = symtable.symtable(text, "<text>", "exec")
    except (SyntaxError, ValueError, RecursionError):
        return set()
    if any(isinstance(node, ast.ImportFrom) and any(name.name == "*" for name in node.names) for node in ast.walk(_parsed(text))):
        return set()
    scopes = list(_scopes(top))
    held = {row.get_name() for row in top.get_symbols() if row.is_assigned() or row.is_imported() or row.is_namespace()}
    held |= {row.get_name() for scope in scopes for row in scope.get_symbols() if row.is_declared_global() and row.is_assigned()}
    return {row.get_name() for scope in scopes for row in scope.get_symbols() if row.is_referenced() and (row.is_global() or scope is top)} - held - BUILTINS


def _bound(tree):
    """Each name that a syntax tree binds, in whatever scope."""
    found = {node.id for node in ast.walk(tree) if isinstance(node, ast.Name) and not isinstance(node.ctx, ast.Load)}
    for node in ast.walk(tree):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            found.add(node.name)
        elif isinstance(node, ast.arg):
            found.add(node.arg)
        elif isinstance(node, ast.alias):
            found.add(node.asname or node.name.split(".")[0])
        elif isinstance(node, ast.ExceptHandler) and node.name:
            found.add(node.name)
    return found


def _names_for(base, function):
    """The names that a block in this function can use: those of the module, of the function and of the functions around it."""
    tree = _parsed(base)
    if any(isinstance(node, ast.ImportFrom) and any(name.name == "*" for name in node.names) for node in ast.walk(tree)):
        return None
    inside = [node for node in ast.walk(tree) if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and function in (node.name, node.lineno)]
    if not inside:
        return _bound(tree)
    top = {row.get_name() for row in symtable.symtable(base, "<text>", "exec").get_symbols() if row.is_assigned() or row.is_imported() or row.is_namespace()}
    around = [node for node in ast.walk(tree) if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
              and any(node.lineno <= own.lineno and own.end_lineno <= node.end_lineno for own in inside)]
    return top.union(*map(_bound, around))


def _uses(tree):
    """Each name that a tree reads, also inside a text such as an annotation or a member of `__all__`."""
    found = {node.id for node in ast.walk(tree) if isinstance(node, ast.Name) and isinstance(node.ctx, ast.Load)}
    for node in ast.walk(tree):
        if isinstance(node, ast.Constant) and isinstance(node.value, str) and re.fullmatch(r"[\w.\[\], |]+", node.value):
            found.update(IDENTIFIER_RE.findall(node.value))
    return found


def _is_quiet(line, code):
    """A comment of the line switches this code of the linter off, or all codes."""
    return re.search(rf"#\s*noqa\b(?:(?!\s*:\s*[A-Z]+\d)|\s*:[^#]*\b{code}\b)", line, re.IGNORECASE) is not None


def _unused(tree, lines, first, last, more, exports=False):
    """(line, kind, name) of each import and each local variable between two lines that nothing reads. With `exports` only an import inside a function counts."""
    used = _uses(tree) | more
    tried = {id(below) for node in ast.walk(tree) if isinstance(node, ast.Try) for below in ast.walk(node)}
    inside = {id(below) for node in ast.walk(tree) if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) for below in ast.walk(node)} if exports else set()
    whole = {code for code in ("F401", "F841") if any(re.match(r"\s*#\s*(?:ruff|flake8)\s*:", line) and _is_quiet(re.sub(r"(?:ruff|flake8)\s*:\s*", "", line, count=1), code) for line in lines)}
    for node in ast.walk(tree):
        if isinstance(node, (ast.Import, ast.ImportFrom)) and first <= node.lineno <= last and id(node) not in tried:
            if getattr(node, "module", None) == "__future__" or "F401" in whole or _is_quiet(lines[node.lineno - 1], "F401") or (exports and id(node) not in inside):
                continue
            for name in node.names:
                own = name.asname or name.name.split(".")[0]
                if own not in used and own != "*" and name.asname != name.name and not _is_quiet(lines[name.lineno - 1], "F401"):
                    yield node.lineno, "import", own
        elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            reads = _uses(node) | {name for below in ast.walk(node) if isinstance(below, (ast.Global, ast.Nonlocal)) for name in below.names}
            if reads & {"locals", "vars", "exec", "eval"}:
                continue
            inner = {id(below) for other in ast.walk(node) if isinstance(other, ast.ClassDef) for below in ast.walk(other)}
            for below in ast.walk(node):
                targets = below.targets if isinstance(below, ast.Assign) else [below.target] if isinstance(below, ast.AnnAssign) and below.value else []
                for target in targets if first <= getattr(below, "lineno", 0) <= last and id(below) not in inner else ():
                    if isinstance(target, ast.Name) and not target.id.startswith("_") and target.id not in reads and "F841" not in whole and not _is_quiet(lines[below.lineno - 1], "F841"):
                        yield below.lineno, "variable", target.id


def python_faults(text, held):
    """Each fault of a Python text. The line counts from 1 in the text."""
    text = textwrap.dedent(text).strip("\n")
    if text.rstrip().endswith(":") and _refusal(text) and not _refusal(f"{text}\n    pass"):
        text += "\n    pass"  # the head of a function without its body
    found, whole, first = [], held.whole, held.first
    if whole is None or _refusal(whole):
        if refused := _refusal(text):
            line, why = refused
            # A list of heads tells the names and leaves the bodies to the runner.
            return [] if PIECE_RE.match(text) or SLOT_RE.search(text) or re.match(r"expected an indented block after (?:function|class) definition", why) else [(line, f"the Python parser refuses it: {why}")]
        whole, first, last = text, 1, text.count("\n") + 1
        names = held.names
    else:
        last, names = held.last, None if held.names is None else set()
    tree = _parsed(whole)
    if names is not None:
        # A piece of a function can return or wait, so it is read inside of one.
        source = whole if held.whole is whole else "async def _block_():\n" + textwrap.indent(whole, "    ") + "\n    return\n"
        loads = {}
        for node in ast.walk(tree):
            if isinstance(node, ast.Name) and isinstance(node.ctx, ast.Load) and first <= node.lineno <= last:
                loads.setdefault(node.id, node.lineno)
        missing = sorted((_undefined(source) & loads.keys()) - names - held.more, key=lambda name: (loads[name], name))
        if missing:
            found.append((loads[missing[0]] - first + 1, f"uses {_listed(missing)}, and neither the block nor its target defines {'it' if len(missing) == 1 else 'them'}"))
    # A file that holds only imports, beside its docstring, hands them to other files.
    only_imports = all(isinstance(node, (ast.Import, ast.ImportFrom)) or (isinstance(node, ast.Expr) and isinstance(node.value, ast.Constant)) for node in tree.body)
    if not only_imports:
        lines = whole.split("\n")
        for kind in ("import", "variable"):
            rows = list(dict.fromkeys((line, name) for line, one, name in _unused(tree, lines, first, last, held.more, held.exports) if one == kind))
            if rows:
                found.append((rows[0][0] - first + 1, f"has the {kind}{'s' if len(rows) > 1 else ''} {_listed(name for _line, name in rows)}, which the result never uses"))
    return found


def _listed(names):
    return ", ".join(f"`{name}`" for name in names)


# ---- another language

def _listed_names(text):
    return frozenset(text.split())


KEYWORDS = _listed_names("""
abstract any as assert async await base bool boolean break byte case catch chan char class const constexpr constructor continue crate debugger declare def default defer del delete
do double dyn elif else elsif end ensure enum explicit export extends extern fallthrough false final finally float fn for foreach friend from func function get go goto guard if impl
implements import in include infer inline instanceof int interface internal is keyof lambda let long loop match mod module mut namespace native never new nil none not null number object
of open operator or override package private protected pub public range readonly ref register require rescue return satisfies sealed select self set short signed sizeof static str strictfp
string struct sub super switch symbol synchronized template then this throw throws trait transient true try type typedef typename typeof uint undefined union unique unknown unless unsafe
unsigned until use using val var virtual void volatile when where while with yield and begin module attr_reader attr_accessor echo array usize isize i8 i16 i32 i64 u8 u16 u32 u64 f32 f64
int8 int16 int32 int64 uint8 uint16 uint32 uint64 float32 float64 rune error iota size_t
""") | {"None", "Some", "Ok", "Err", "Self", "True", "False"}
KNOWN = {
    "script": _listed_names("""
AbortController AggregateError Array ArrayBuffer Atomics BigInt Blob Boolean Buffer Date Error Event EventTarget FormData Function Headers Infinity Intl JSON Map Math NaN Number Object
Partial Pick Omit Record Readonly Required Exclude Extract ReturnType Parameters Awaited NonNullable InstanceType Iterable Iterator AsyncIterable AsyncIterator Generator AsyncGenerator
PromiseLike ArrayLike ReadonlyArray ReadonlyMap ReadonlySet HTMLElement Element Node NodeJS Document Window React JSX Promise Proxy RangeError ReferenceError Reflect RegExp Request Response Set String
Symbol SyntaxError TextDecoder TextEncoder TypeError URL URLSearchParams Uint8Array Uint16Array Uint32Array Int8Array Int16Array Int32Array Float32Array Float64Array WeakMap WeakRef WeakSet
__dirname __filename alert arguments atob btoa cancelAnimationFrame clearImmediate clearInterval clearTimeout console crypto decodeURI decodeURIComponent document encodeURI
encodeURIComponent exports fetch global globalThis isFinite isNaN localStorage location navigator parseFloat parseInt performance process queueMicrotask requestAnimationFrame sessionStorage
setImmediate setInterval setTimeout structuredClone window describe it test expect beforeEach afterEach beforeAll afterAll jest vi
"""),
    None: _listed_names("""
append cap clear close complex copy imag len make max min panic print println printf real recover String Vec Box Option Result Rc Arc HashMap HashSet Iterator Clone Copy Debug Default
Drop From Into Integer Double Long Boolean Character Object List Map Set Array ArrayList Exception RuntimeException IllegalArgumentException System Math Console Task File puts gets p raise
loop proc freeze attr_writer private_constant each malloc free memcpy strlen std cout cin endl NULL Int Bool Unit Pair Any listOf mapOf setOf isset empty count strlen implode explode
""")}
STRINGS_RE = re.compile(r"/\*.*?\*/|//[^\r\n]*|\"(?:\\.|[^\"\\\n])*\"|'(?:\\.|[^'\\\n])*'|`(?:\\.|[^`\\])*`", re.DOTALL)
# The languages with regular expressions between slashes, and the words behind which one can open.
_OPENERS = _listed_names("return typeof instanceof in of new delete void throw case do else yield await default")
REGEX_AFTER = {"JavaScript": _OPENERS, "TypeScript": _OPENERS, "Ruby": _listed_names("return if elsif unless while until when case in and or not then do else yield puts p")}
REGEX_RE = re.compile(r"/(?![*/])(?:\\[^\n]|\[(?:\\[^\n]|[^\]\\\n])*\]|[^/\\\[\n])+/[A-Za-z]*")
TOKEN_RE = re.compile(r"\s+|[\w$]+|=>|\+\+|--|[^\w\s$]")
NAMED_FUNCTION_RE = re.compile(r"\b(?:func|fn|fun|def|function)\s+(?:\([^)]*\)\s*)?[\w.]+")
DECLARES_RE = re.compile(r"\b(?:const|let|var|val|mut|class|interface|type|enum|struct|trait|function|func|fn|fun|def|import|use|using|catch|for|mod|namespace|package)\b([^\n;=]*)")


def _unquoted_code(text, words_before):
    """The text without its comments, strings and regular expressions. A slash behind a value divides, and so it opens none. JSX closes a tag with one."""
    pieces, at, last, opened = [], 0, "", []  # `last` is the sign or word in front, and `x` stands for a value
    while at < len(text):
        sign = text[at]
        found = STRINGS_RE.match(text, at) if sign in "/\"'`" else None
        if found:
            pieces.append(" " if sign == "/" else ' "" ')
            last = last if sign == "/" else "x"
        elif sign == "/" and (last in ("", "=>", *"(,=:[!&|?{;+-*%^~") or last in words_before or (last == "}" and not text[text.rfind("\n", 0, at) + 1:at].strip())) and (
                not text.startswith("/>", at) or last in ("(", ",", "=", "=>")) and (found := REGEX_RE.match(text, at)):
            pieces.append(' "" ')
            last = "x"
        else:
            found = TOKEN_RE.match(text, at)
            word = found[0]
            pieces.append(word)
            if word == "(":
                opened.append(last in ("if", "while", "for", "with"))
            is_value = last not in words_before and re.fullmatch(r"[\w$]+|[)\]]", last)
            if word in ("++", "--") or (word == "!" and is_value and not text[at - 1].isspace()) or (last == "." and word[0] not in " \t\r\n."):
                last = "x"  # a count, a sign that a value is not null, and a member
            elif word == ")":
                last = "" if opened and opened.pop() else ")"
            elif not word.isspace():
                last = word
        at = found.end()
    return "".join(pieces)


@functools.lru_cache(maxsize=64)
def _uncoded(text, language):
    """The text without its comments and its literals."""
    if language in REGEX_AFTER:
        text = _unquoted_code(text, REGEX_AFTER[language])
    else:
        text = STRINGS_RE.sub(lambda found: " " if found[0][0] in "/" else ' "" ', text)
    return re.sub(r"#[^\r\n]*", " ", text) if language in ("Ruby", "PHP") else text


def other_names(text, target, language="JavaScript"):
    """The names that a text uses, in the order of their first place. A declared name, a key, a type behind a colon and the member of an object are none."""
    code = _uncoded(text, language)
    declared = set(IDENTIFIER_RE.findall(" ".join(NAMED_FUNCTION_RE.findall(code))))
    for found in DECLARES_RE.finditer(code):
        declared.update(IDENTIFIER_RE.findall(found[1]))
    for found in re.finditer(r"\(([^()]*)\)\s*(?::[^={}\n]+)?(?:=>|\{|->|:)|(\w+)\s*=>|\|([^|\n]*)\|", code):  # the parameters
        if not re.search(r"\b(?:if|while|until|unless|switch|match|with)\s*\Z", code[:found.start()]):
            declared.update(IDENTIFIER_RE.findall(" ".join(filter(None, found.groups()))))
    declared.update(re.findall(r"([^\W\d]\w*)\s*(?::=|=(?![=>]))", code))
    for found in re.finditer(r"[{\[(]([^{}\[\]()]*)[}\])]\s*(?::=|=(?!=))|([\w, \t]+):=", code):
        declared.update(IDENTIFIER_RE.findall(" ".join(filter(None, found.groups()))))
    held = declared | KEYWORDS | KNOWN[FAMILY.get(language)] | set(IDENTIFIER_RE.findall(_uncoded(target, language)))
    found = [name[0] for name in IDENTIFIER_RE.finditer(code)
             if not re.search(r"(?:\.|->|::|@|\$|<|</|:\s*)\Z", code[max(0, name.start() - 3):name.start()]) and not re.match(r"\s*(?::|=(?!=)|::|!)", code[name.end():name.end() + 4])]
    return [name for name in dict.fromkeys(found) if name not in held]


# ---- the texts that a task prescribes

def _language_of(path):
    ending = re.search(r"\.\w+\Z", path)
    return next((name for name, endings in LANGUAGES.items() if ending and ending[0].lower() in endings), None)


def _is_code(text, language):
    """Whether `new` holds code, and not the name of a function or a sentence about it."""
    if "\n" in text.strip():
        lines = [line for line in text.strip().split("\n") if line.strip()]
        return language != "python" or not _refusal(textwrap.dedent(text).strip("\n")) or sum(bool(STATEMENT_RE.match(line) or OPENS_RE.match(line) or re.match(
            r"\s*(?:(?:if|for|while|with|try|else|elif|except|finally|return|pass)\b|@|#).*", line) or re.fullmatch(r"\s*[\w.]+\(.*\)\s*", line)) for line in lines) * 2 >= len(lines)
    if language in ("json", "toml"):
        return bool(re.match(r"\s*[{\[\"']", text)) or (language == "toml" and "=" in text)
    return bool(STATEMENT_RE.match(text)) if language == "python" else bool(re.search(r"[;{}]\s*$|^\s*(?:const|let|var|return|import)\s", text))


def _read(path):
    """(the text of a file or None, why nobody can read it although it exists or "")."""
    from plan_part_rules import text_lines
    from plan_value_checks import file_bytes
    lines = text_lines(path)
    return ("\n".join(lines) + "\n", "") if lines is not None else (None, file_bytes(path)[1])


def blocks_of(plan):
    """[`Block`] for each text that a pending task tells the runner to write. A target that nobody can read leaves each check that asks incomplete."""
    found, lost = plan._once("code blocks", lambda: _blocks(plan))
    for why in lost:
        plan.incomplete(why)
    return found


def _blocks(plan):
    """(the blocks, why nobody could read a target)."""
    from plan_checks import short
    from plan_fields import _plain
    from scaffold_plan import _file_key, _home_outputs, _is_text, _located, _rows
    found, files, lost = [], {}, []
    for where, up, task in plan.tasks:
        if not up["pending"]:
            plan.left_out([plan.session_of(up)])
            continue
        at, session, name = short(where), plan.session_of(up), plan.task_id(up)
        code = {}
        for out in _rows(task, "outputs"):
            language = _language_of(out["path"].strip()) if _is_text(out.get("path")) and out.get("action") != "delete" else None
            if language:
                code[_file_key(out["path"], up)] = (language, out)
        for key, (_language, out) in code.items():
            if key not in files:
                source = _file_key(out["moved_from"], up) if out.get("action") == "move" and _is_text(out.get("moved_from")) else key
                files[key], why = _read(plan.root / source)
                if why:
                    lost.append(f"{source}, the target of a change, cannot be read: {why}")
        if not code:
            continue
        changes = [(spot, change, [_file_key(out["path"], up) for out in _home_outputs(change, task, up) if _is_text(out.get("path"))]) for spot, change in _located(task, "changes", at)]
        for spot, change, homes in changes:
            if not _is_text(change.get("new")) or change.get("kind") in ("design", "rename", "move", "split", "merge", "remove"):
                continue
            text = _plain(change["new"], up)
            for key in homes:
                if key in code and _is_code(text, code[key][0]):
                    found.append(Block(text, code[key][0], key, files[key], f"{spot}.new", plan.place(session, change["new"]), session, name, change, "", change.get("step"), changes, up))
        found += _fenced(plan, up, code, files, changes, session, name)
    return found, lost


def _fenced(plan, up, code, files, changes, session, name):
    """The blocks with a language below the steps of a task file."""
    from plan_blind_checks import _file_of
    from plan_texts import FENCE_RE, fences
    file = _file_of(plan, session, up["task"].get("number"))
    if not file:
        return
    lines = plan.tree.text(file).split("\n")
    inside, in_steps, step, k = fences(lines)[1], False, None, 0
    while k < len(lines):
        line = lines[k]
        if k not in inside:
            if line.startswith("## "):
                in_steps, step = line.startswith("## Execution Steps"), None
            elif in_steps and (number := STEP_RE.match(line)):
                step = int(number[1])
            k += 1
            continue
        end = next(j for j in range(k + 1, len(lines) + 1) if j not in inside or (j > k and _closes(lines, k, j)))
        opened = FENCE_RE.fullmatch(line)
        language = TAGS.get(re.split(r"[\s{,:]", opened[2].strip().lower(), maxsplit=1)[0]) if opened and in_steps else None
        above = next((lines[j] for j in range(k - 1, -1, -1) if lines[j].strip()), "")
        own = {key: row for key, row in code.items() if row[0] == language or {row[0], language} == {"JavaScript", "TypeScript"}}
        text = textwrap.dedent("\n".join(lines[k + 1:end]))
        if own and text.strip() and not above.startswith("#") and not FAULTY_RE.search(above) and not FAULTY_RE.search(opened[2]) and not re.match(
                r"\s*(?:#|//)\s*(?:wrong|bad|faulty|fails|before|today)\b", text, re.IGNORECASE):
            named = [key for key in own if key.rsplit("/", 1)[-1] in above] or [
                key for _spot, change, homes in changes if change.get("step") == step for key in homes if key in own] or list(own)
            key = named[0]
            base = files[key]
            if len(set(named)) > 1:  # nobody can tell the file, so each of them counts
                key, held = " or ".join(dict.fromkeys(named)), [files[one] for one in dict.fromkeys(named)]
                base = "\n".join(held) if all(one is not None for one in held) else None
            yield Block(text, own[named[0]][0], key, base, f"{plan_doc(file)} Execution Steps", {"file": plan.tree.shown(file), "line": k + 2}, session, name, None, above, step, changes, up)
        k = max(end + 1, k + 1)


def _closes(lines, start, k):
    from plan_texts import FENCE_RE
    if k >= len(lines):
        return True
    opened, here = FENCE_RE.fullmatch(lines[start]), FENCE_RE.fullmatch(lines[k])
    return bool(opened and here and not here[2].strip() and here[1][0] == opened[1][0] and len(here[1]) >= len(opened[1]))


def plan_doc(file):
    from plan_build import doc_id
    return doc_id(file.rsplit("/", 1)[-1].replace("-META-", "-", 1)) or ""


# ---- the place of a text in its target

def _spot(base, text):
    """(start, end) of words that stand once in a file, whatever their blanks are, or None."""
    form = r"\s+".join(map(re.escape, text.split()))
    hits = list(re.finditer(form, base)) if form else []
    return hits[0].span() if len(hits) == 1 else None


def _depth(lines):
    """The smallest indent of the lines that hold a text."""
    return min((len(line) - len(line.lstrip()) for line in lines if line.strip()), default=0)


def _fitted(block, head, typed, shifted, tail, deepest):
    """The text as it is typed, or with the indent of its place in front of each line. Of two forms that the parser takes, the depth of the later lines tells which one the author meant."""
    later = [line for line in typed.split("\n")[1:] if line.strip()]
    forms = [typed, shifted] if later and _depth(later) >= deepest else [shifted, typed]
    if block.language != "python":
        return forms[0]
    return next((form for form in forms if not _refusal(head + form + tail)), forms[0])


def _levelled(text):
    """A text whose first line starts behind its indent, with this line as deep as the next ones, when only that makes it readable."""
    text = textwrap.dedent(text).strip("\n")
    first, _sign, rest = text.partition("\n")
    moved = textwrap.dedent(" " * _depth(rest.split("\n")) + text)
    return moved if first[:1].strip() and _refusal(text) and not _refusal(moved) else text


def _merged(block):
    """(the target file with the text in it, the first and the last line of the text there), or None when nobody can tell its place."""
    if block.base is None or block.change is None:
        return None
    text, raw, change = textwrap.dedent(block.text).strip("\n"), block.text.strip("\n"), block.change
    from plan_fields import _plain
    old = _plain(change["old"], block.up) if isinstance(change.get("old"), str) else ""
    after = _plain(change["after"], block.up).strip() if isinstance(change.get("after"), str) else ""
    if change.get("kind") == "copy":
        old = ""
    if old and (spot := _spot(block.base, old)):
        start = block.base.rfind("\n", 0, spot[0]) + 1
        front = block.base[start:spot[0]]
        body, tail = front + text, block.base[spot[1]:]
        if not front.strip():
            lines = old.strip("\n").split("\n")
            own = len(lines[0]) - len(lines[0].lstrip())  # what `old` itself holds of the indent
            deepest = min([len(front), *([_depth(lines[1:])] if len(lines) > 1 and _depth(lines[1:]) else [])])
            body = _fitted(block, block.base[:start], front[:max(0, len(front) - own)] + raw, textwrap.indent(text, front), tail, deepest)
        whole = block.base[:start] + body + tail
        first = block.base.count("\n", 0, start) + 1
    elif re.fullmatch(r'".*\S.*"', after, re.DOTALL) and (spot := _spot(block.base, after[1:-1])):
        start, stop = block.base.rfind("\n", 0, spot[1] - 1) + 1, block.base.find("\n", spot[1] - 1)
        line = block.base[start:stop]
        depth = line[:len(line) - len(line.lstrip())] + ("    " if line.rstrip().endswith(":") else "")
        depth = "" if OPENS_RE.match(text) and not line[:1].isspace() else depth
        head, tail = block.base[:stop + 1], f"\n{block.base[stop + 1:]}"
        body = _fitted(block, head, raw if raw[:1].isspace() else depth + raw, textwrap.indent(text, depth), tail, len(depth))
        whole = head + body + tail
        first = block.base.count("\n", 0, stop) + 2
    else:
        return None
    return whole, first, first + body.count("\n")


def _function(block):
    """The function of the target file that a block belongs to, or None."""
    names = {found[1] for found in map(OPENS_RE.match, (block.base or "").split("\n")) if found}
    changes = [block.change] if block.change else [change for _spot_, change, _homes in block.change_rows if block.step is not None and change.get("step") == block.step]
    said = re.findall(r"`([\w.]+)(?:\([^`]*\))?`", block.above)
    for change in changes:
        homes = change.get("home") if isinstance(change.get("home"), list) else []
        said += [text.split()[-1] for text in homes if isinstance(text, str) and len(text.split()) > 1]
        said += [found[1] for key in ("new", "old") if isinstance(change.get(key), str) and (found := CALLED_RE.fullmatch(change[key]))]
        for key in ("after", "old"):
            text = change.get(key).strip().strip('"') if isinstance(change.get(key), str) else ""
            spot = _spot(block.base, text) if text and block.base else None
            if spot:
                line = block.base.count("\n", 0, max(spot[0], spot[1] - 1)) + 1
                around = [node for node in ast.walk(_parsed(block.base)) if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.lineno <= line <= node.end_lineno]
                if around:
                    return max(around, key=lambda node: node.lineno).lineno
    return next((name.rsplit(".", 1)[-1] for name in said if name.rsplit(".", 1)[-1] in names), None)


def _more_names(plan, block):
    """The names in the other changes of the target file, whatever task makes them, and in the names of its parts."""
    from scaffold_plan import _file_key, _home_outputs, _is_text, _rows
    keys, found = set(block.key.split(" or ")), set()
    for _where, up, task in plan.tasks:
        for change in _rows(task, "changes"):
            if change is not block.change and _is_text(change.get("new")) and any(_is_text(out.get("path")) and _file_key(out["path"], up) in keys for out in _home_outputs(change, task, up)):
                found.update(IDENTIFIER_RE.findall(change["new"]))
        for out in _rows(task, "outputs"):
            if _is_text(out.get("path")) and _file_key(out["path"], up) in keys:
                found.update(name for part in _rows(out, "holds") for name in IDENTIFIER_RE.findall(str(part.get("name"))))
    return found


def _faults(plan, block, blocks):
    """[(line in the block, message)] of one block."""
    more = _more_names(plan, block)
    more |= {name for other in blocks if other is not block and other.key == block.key for name in IDENTIFIER_RE.findall(other.text)}
    edited = block.base is None and any(out.get("action") in ("edit", "move") for out in block.up["task"]["outputs"] if isinstance(out, dict) and out.get("path"))
    if block.language == "python":
        exports = any(key.rsplit("/", 1)[-1] == "__init__.py" for key in block.key.split(" or "))
        broken = block.base is not None and _refusal(block.base)
        merged = None if broken else _merged(block)
        # The place of such a text is typed, but nobody can find it.
        text = _levelled(block.text) if merged is None and block.change and (block.change.get("old") or block.change.get("after")) else block.text
        if broken:
            return python_faults(text, Target(None, 1, 1, None, more, exports))
        # Nobody knows the names of a target that an earlier task makes, of left out code, and around loose statements for a new file or one of several files.
        loose = merged is None and (block.base is None or " or " in block.key) and not re.search(r"^(?:import|from|(?:async\s+)?def|class)\b|^@", textwrap.dedent(block.text), re.MULTILINE)
        names = None if edited or loose or SHORTENED_RE.search(block.text) else _names_for(block.base, _function(block)) if block.base is not None else set()
        return python_faults(text, Target(*(merged or (None, 1, 1)), names, more, exports))
    if block.language in ("json", "toml"):
        return _data_faults(block)
    if edited or SHORTENED_RE.search(block.text) or (block.base is None and not re.search(r"^\s*(?:import|use|using|package|const \w+ = require)\b", block.text, re.MULTILINE)):
        return []
    missing = [name for name in other_names(block.text, block.base or "", block.language) if name not in more]
    line = next((k for k, text in enumerate(block.text.strip("\n").split("\n"), 1) if missing and re.search(rf"\b{re.escape(missing[0])}\b", text)), 1)
    message = (f"uses {_listed(missing)}, and neither the block nor its target defines {'it' if len(missing) == 1 else 'them'}. This machine has no parser for {block.language}, "
               "so only the names were compared")
    return [(line, message)] if missing else []


def _data_faults(block):
    if block.language == "json":
        load = json.loads
    else:
        try:
            from tomllib import loads as load
        except ImportError:
            return []

    def refused(text):
        try:
            load(text)
        except (ValueError, RecursionError) as exc:
            return exc
        return None
    if re.search(r"^\s*(?:\.\.\.|\u2026|//|<)", block.text, re.MULTILINE):
        return []  # a shortened example
    merged = _merged(block)
    if merged and not refused(block.base):
        wrong = refused(merged[0])
    elif block.change and block.base is not None:
        return []
    else:
        wrong = refused(block.text) if block.language == "toml" or re.match(r"\s*[{\[]", block.text) else None
    return [(1, f"the {block.language.upper()} parser refuses it: {wrong}")] if wrong else []


def _text_code(plan):
    blocks = blocks_of(plan)
    for block in blocks:
        lines = textwrap.dedent(block.text).strip("\n").split("\n")
        shown = next((line.strip() for line in lines if line.strip()), "")
        lead = len(block.text) - len(block.text.lstrip("\n"))
        for line, message in _faults(plan, block, blocks):
            place = {**block.place, "line": block.place["line"] + lead + line - 1} if block.change is None else block.place
            yield plan.finding(f"{block.name}: the code block `{shown}` for {block.key} {message}. Correct the code, or say in the text what the runner adds. Mark an example that must fail with "
                               "the word `fails` above it" if block.change is None else f"{block.name}: the text `{shown}` for {block.key} {message}. Correct the code in `new`",
                               command=lines[min(line, len(lines)) - 1].strip(), field=block.field, session=block.session, **place)


# ---- the list

_TASK = {"outputs": [{"path": "tools/rows.py", "action": "create"}], "steps": [{"text": "Write the reader."}]}


def _step(code):
    return sample(_TASK, docs={"ABC-S01-01-01-Sonnet-One.md": f"# Task\n\n## Execution Steps\n\n1. Write the reader.\n\n   ```python\n{textwrap.indent(code, '   ')}\n   ```\n"})


CHECKS = ({"id": "text-code", "versions": (2,), "moments": ("lint", "build"), "severity": SEVERITY_WARNING, "run": _text_code,
           "bad": _step("def read_rows(path):\n    return path.read_text(encoding=config.encoding)"),
           "good": _step("def read_rows(path, config):\n    return path.read_text(encoding=config.encoding)")},)
