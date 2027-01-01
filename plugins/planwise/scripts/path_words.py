"""The file paths that a plan text names in its code spans.

``paths(text, first_word=False)`` returns them in order, each as the text spells it. The
Write-Set reader and the rules of ``lint_execution_input_plan.py`` call it, for a plan of
each version.

A code span names a path in one of these cases:

- It holds a slash.
- Its last part ends in an extension: ``notes.md``.
- Its last part is a dot name: ``.gitignore``, ``.env.local``. A dot name starts with one dot,
  holds a letter, and holds only letters, digits, ``_``, ``-`` and further dots.

A span of dots only names no path. Neither does a last part made only of known endings, such as
``.md`` or ``.d.ts``, unless the span holds a slash. ``KNOWN_ENDINGS`` is that closed list.

What it cannot see: a file with no slash, no extension and no dot in front, such as
``Makefile``. It cannot tell an ending that is not in the list, or an attribute such as
``.append``, from a dot name, so it reads both as paths.
"""

from __future__ import annotations

import re
from pathlib import Path

PATH_TOKEN_RE = re.compile(r"`(?P<path>[^`\s*{}<>]+)`")
CODE_SPAN_RE = re.compile(r"`(?P<inner>[^`\r\n]+)`")
FILE_EXTENSION_RE = re.compile(r"\.[A-Za-z0-9]+")
DOT_NAME_RE = re.compile(r"\.(?=[\w.-]*[^\W\d_])\w[\w.-]*")
# The endings of code and text files, and the middle words of a double ending such as ``.d.ts``.
KNOWN_ENDINGS = frozenset({
    "d", "min", "test", "spec", "md", "mdx", "markdown", "rst", "txt", "text", "html", "htm", "xml", "svg",
    "css", "scss", "sass", "less", "csv", "tsv", "log", "json", "jsonl", "json5", "yaml", "yml", "toml", "ini",
    "cfg", "conf", "lock", "template", "tmpl", "j2", "patch", "diff", "py", "pyi", "ipynb", "sh", "bash", "zsh",
    "ps1", "psm1", "bat", "cmd", "js", "jsx", "mjs", "cjs", "ts", "tsx", "mts", "cts", "vue", "svelte", "rb",
    "go", "rs", "java", "kt", "kts", "scala", "swift", "c", "h", "cc", "cpp", "cxx", "hpp", "cs", "fs", "php",
    "pl", "lua", "r", "sql",
})


def _names_a_path(token: str) -> bool:
    if "/" in token:
        return True
    folder, _, name = token.rpartition("\\")
    if name.startswith("."):
        words = [word for word in name.lower().split(".") if word]
        if KNOWN_ENDINGS.issuperset(words):  # also true of a name with no word: dots only
            return False
        # A backslash with nothing before it escapes the dot of a pattern: ``\.gitignore``.
        if DOT_NAME_RE.fullmatch(name) and (folder or "\\" not in token):
            return True
    return bool(FILE_EXTENSION_RE.fullmatch(Path(name).suffix or "-"))


def paths(text: str, first_word: bool = False) -> list[str]:
    """Backticked file paths in `text`, without wildcards or placeholders.

    With `first_word` set, a code span names a path when its first word does, so a span that
    holds text after the path (the plan writer's form for a spec output) still yields it.
    """
    if first_word:
        words = (match["inner"].split(None, 1) for match in CODE_SPAN_RE.finditer(text))
        tokens = [word[0] for word in words if word and not set(word[0]) & set("*{}<>")]
    else:
        tokens = [match["path"] for match in PATH_TOKEN_RE.finditer(text)]
    return [token for token in (token.rstrip(",.;") for token in tokens) if _names_a_path(token)]
