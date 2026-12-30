#!/usr/bin/env python3
"""Regenerate plugins/planwise/manifests/rule-history.json from git history.

Dev-repo tool. It needs this repository's git history, which a consumer
install does not carry, so it lives outside the shipped subtree. The manifest
it writes DOES ship: `rule_divergence._classify_diverged` reads it to recognise
an installed rule whose body equals a body the plugin shipped at any earlier
commit. Upgrade then adopts the current shipped body with no comparator, no
transfer and no HAS_UNIQUE verdict.

For every filename in rule_registry.INSTALLED_RULES, rule_registry.DESCOPED_RULES
and style_rules.STYLE_RULES the tool walks the history of HEAD for
plugins/planwise/references/<filename>, digests every distinct blob the file has
had there (plus the working-tree body), and adds the digests to the list the
manifest holds. It never removes a held digest: a squash merge leaves earlier
bodies unreachable, and the manifest is then their only record. Every commit's
body is included, released or not. A superset is harmless, because no user edit
produces a body that equals an unreleased commit by accident.
tools/history_manifest.py holds the walk, the merge and the check.

Usage (from the plugin repo root, or with absolute paths):
    python tools/gen_rule_history.py            # rewrite the manifest
    python tools/gen_rule_history.py --check    # exit 1 if it would change

The digest is rule_divergence.rule_history_digest(). The classifier and this
tool share that one function, so they can never disagree.
"""

import sys
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
SCRIPTS = REPO / "plugins" / "planwise" / "scripts"
REFERENCES_REL = Path("plugins") / "planwise" / "references"
sys.path.insert(0, str(SCRIPTS))

# init_project is the scripts package's import root. Import it first, as every
# test and handler entry point does, so the sibling modules below resolve
# without tripping the import cycle.
import init_project  # noqa: F401 -- sys.path must be set first; resolves the import cycle
from history_manifest import HistoryManifest, run
from rule_divergence import RULE_HISTORY_MANIFEST, rule_history_digest
from rule_registry import DESCOPED_RULES, INSTALLED_RULES
from style_rules import STYLE_RULES


def listed_rule_filenames() -> list[str]:
    """Every rule reference the upgrade can compare, in a stable order."""
    names = [name for name, _ in INSTALLED_RULES]
    names += [name for name, _ in DESCOPED_RULES]
    names += [name for name, _ in STYLE_RULES]
    return sorted(set(names))


HISTORY = HistoryManifest(
    label="rule",
    repo=REPO,
    folder=REFERENCES_REL,
    names=tuple(listed_rule_filenames()),
    digest=rule_history_digest,
    path=RULE_HISTORY_MANIFEST,
    header={
        "normalization": "read as utf-8-sig (BOM stripped), CRLF -> LF, paths: and "
                         "consult-when: keys removed, sha256 hex "
                         "(rule_divergence.rule_history_digest)",
        "purpose": "Every body each installed, de-scoped and style rule reference has "
                   "ever shipped with. rule_divergence._classify_diverged returns SUBSET "
                   "at exact confidence for an installed body matching any listed digest, "
                   "so an unedited older rule is adopted without a transfer. Regenerate "
                   "with tools/gen_rule_history.py after editing a listed reference; "
                   "tests/test_rule_history.py enforces it.",
    },
)


def main(argv: list[str] | None = None) -> int:
    return run(HISTORY, __doc__.splitlines()[0], argv)


if __name__ == "__main__":
    sys.exit(main())
