#!/usr/bin/env python3
"""Regenerate plugins/planwise/manifests/agent-history.json from git history.

Dev-repo tool — it needs this repository's git history, which a consumer
install does not carry, so it lives outside the shipped subtree. The manifest
it writes DOES ship: doctor's orphaned-agent-mirror sweep reads it to recognise
an installed mirror that is byte-exact to a body the agent shipped with at any
earlier commit ("historical-exact"), which is the only way a stale copy stays
classifiable after a release that relocated content OUT of the agent.

For every filename in doctor_sweeps.FORMERLY_MIRRORED_AGENTS the tool walks the
history of HEAD for plugins/planwise/agents/<filename>, digests every distinct
blob the file has had there (plus the working-tree body), and adds the digests to
the list the manifest holds. It never removes a held digest: a squash merge leaves
earlier bodies unreachable, and the manifest is then their only record. Every
commit's body is included, released or not: a superset is harmless — no user edit
produces a byte-exact match to an unreleased commit by accident — and it means a
manifest regenerated late still covers what shipped. tools/history_manifest.py
holds the walk, the merge and the check.

Usage (from the plugin repo root, or with absolute paths):
    python tools/gen_agent_history.py            # rewrite the manifest
    python tools/gen_agent_history.py --check    # exit 1 if it would change

Normalization is doctor_sweeps.history_digest() — the sweep and this tool
share one function so they can never disagree.
"""

import sys
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
SCRIPTS = REPO / "plugins" / "planwise" / "scripts"
AGENTS_REL = Path("plugins") / "planwise" / "agents"
sys.path.insert(0, str(SCRIPTS))

# init_project is the scripts package's import root: doctor_sweeps imports it
# and it imports doctor_sweeps back through artifact_upgrade, so importing
# doctor_sweeps first trips that cycle. Import the root first, as every test
# and handler entry point does, then pull the sweep's public names.
import init_project  # noqa: F401 -- sys.path must be set first; resolves the import cycle
from doctor_sweeps import (
    AGENT_HISTORY_MANIFEST,
    FORMERLY_MIRRORED_AGENTS,
    history_digest,
)
from history_manifest import HistoryManifest, run

HISTORY = HistoryManifest(
    label="agent",
    repo=REPO,
    folder=AGENTS_REL,
    names=tuple(FORMERLY_MIRRORED_AGENTS),
    digest=history_digest,
    path=REPO / "plugins" / "planwise" / AGENT_HISTORY_MANIFEST,
    header={
        "normalization": "read as utf-8-sig (BOM stripped), CRLF -> LF, sha256 hex "
                         "(doctor_sweeps.history_digest)",
        "purpose": "Every body each formerly-mirrored agent has ever shipped with. "
                   "doctor's orphaned-agent-mirror sweep marks an installed mirror "
                   "matching any listed digest REMOVABLE (historical-exact). "
                   "Regenerate with tools/gen_agent_history.py after editing a "
                   "listed agent; tests/test_agent_history.py enforces it.",
    },
)


def main(argv: list[str] | None = None) -> int:
    return run(HISTORY, __doc__.splitlines()[0], argv)


if __name__ == "__main__":
    sys.exit(main())
