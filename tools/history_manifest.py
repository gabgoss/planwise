"""The walk, the merge and the check behind the two history manifests.

Dev-repo module, shared by tools/gen_agent_history.py and tools/gen_rule_history.py.
Each manifest lists a digest of every body that a shipped file ever had, so an
older installed copy stays recognisable.

The manifest only grows. The merged set of one file is the digests that the
manifest holds or held in any version on the history of HEAD, the digest of every
body on that history, and the digest of the working-tree body. A squash merge
leaves the earlier bodies of a branch unreachable, so the bodies in git cannot
rebuild their digests, and the manifest is their only record. The walk reads HEAD
and not every ref, because a walk over every ref makes the result depend on the
unmerged branches of one clone. During a merge it reads the side that comes in too.
"""

import argparse
import dataclasses
import datetime
import json
import subprocess
import sys
from collections.abc import Callable, Iterator
from pathlib import Path


@dataclasses.dataclass(frozen=True)
class HistoryManifest:
    """One manifest: which files it covers, how a body is digested, where it lies."""

    label: str                      # "agent" or "rule"
    repo: Path                      # the git repository to walk
    folder: Path                    # the folder of the files, relative to `repo`
    names: tuple[str, ...]          # the listed filenames, in manifest order
    digest: Callable[[str], str]    # the digest that the shipped reader uses too
    path: Path                      # the manifest file
    header: dict[str, str]          # the fixed texts written above the block

    @property
    def block(self) -> str:
        """The manifest key that holds the digests."""
        return self.label + "s"


def _git(repo: Path, *args: str, stdin: bytes = b"") -> bytes:
    return subprocess.run(["git", "-C", str(repo), *args], check=True, input=stdin,
                          capture_output=True).stdout


def _versions_on_head(repo: Path, rel: str) -> Iterator[bytes]:
    """Each distinct content that `rel` has on the history of HEAD, both sides of a merge.

    A merge that is not committed yet counts too: HEAD does not reach its other side.
    """
    merging = subprocess.run(["git", "-C", str(repo), "rev-parse", "--verify", "-q",
                              "MERGE_HEAD"], capture_output=True, check=False).returncode == 0
    heads = ["HEAD", "MERGE_HEAD"] if merging else ["HEAD"]
    shas = _git(repo, "log", *heads, "--full-history", "--format=%H", "--", rel).split()
    asked = b"".join(sha + b":" + rel.encode() + b"\n" for sha in shas)
    out = _git(repo, "cat-file", "--batch", stdin=asked)
    seen_blobs: set[bytes] = set()
    at = 0
    while at < len(out):  # each answer: a header line, then the content and a newline
        end = out.index(b"\n", at)
        header = out[at:end].split()
        at = end + 1
        if header[-1] == b"missing":
            continue  # the file did not exist at this commit (deleted or renamed)
        blob, size = header[0], int(header[2])
        if blob not in seen_blobs:
            seen_blobs.add(blob)
            yield out[at:at + size]
        at += size + 1


def historical_digests(spec: HistoryManifest, filename: str) -> set[str]:
    """The digest of every body `filename` has on the history of HEAD and on disk."""
    rel = (spec.folder / filename).as_posix()
    digests = {spec.digest(body.decode("utf-8-sig"))
               for body in _versions_on_head(spec.repo, rel)}
    live = spec.repo / rel
    if live.is_file():
        digests.add(spec.digest(live.read_text(encoding="utf-8-sig")))
    return digests


def read_block(spec: HistoryManifest, text: str) -> tuple[dict, dict[str, list[str]]]:
    """The manifest in `text` and its digest block. Raises ValueError when it has none."""
    doc = json.loads(text)
    block = doc.get(spec.block) if isinstance(doc, dict) else None
    if not isinstance(block, dict) or not all(
            isinstance(digests, list) and all(isinstance(d, str) for d in digests)
            for digests in block.values()):
        raise ValueError(f"no readable \"{spec.block}\" block")
    return doc, block


def recorded_digests(spec: HistoryManifest, held: dict[str, list[str]]) -> dict[str, set[str]]:
    """The held digests plus those of every manifest version on the history of HEAD.

    An earlier version shows a digest that a deleted file or a badly settled merge
    conflict lost, which neither the file on disk nor the bodies in git can show.
    """
    recorded = {name: set(digests) for name, digests in held.items()}
    for content in _versions_on_head(spec.repo, spec.path.relative_to(spec.repo).as_posix()):
        try:
            _, block = read_block(spec, content.decode("utf-8"))
        except ValueError:
            continue  # a broken version was committed once; the others still count
        for name, digests in block.items():
            recorded.setdefault(name, set()).update(digests)
    return recorded


def merged_block(spec: HistoryManifest, held: dict[str, list[str]]) -> dict[str, list[str]]:
    """Every recorded digest plus every digest git and the working tree can show.

    A recorded file that is no longer listed keeps its digests, after the listed ones.
    """
    recorded = recorded_digests(spec, held)
    listed = {name: historical_digests(spec, name) | recorded.pop(name, set())
              for name in spec.names}
    return {name: sorted(digests) for name, digests in (listed | recorded).items()}


def run(spec: HistoryManifest, description: str, argv: list[str] | None = None) -> int:
    """The command line of one generator: rewrite the manifest, or `--check` it."""
    parser = argparse.ArgumentParser(description=description)
    parser.add_argument("--check", action="store_true",
                        help=f"exit 1 when the on-disk manifest's {spec.block} block differs")
    args = parser.parse_args(argv)
    title = f"{spec.label}-history manifest"

    doc, held = None, {}
    try:
        doc, held = read_block(spec, spec.path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        if args.check:
            print(f"{title} missing or unreadable: {spec.path}", file=sys.stderr)
            return 1
    except (OSError, ValueError) as exc:
        print(f"{title} missing or unreadable: {spec.path}\n"
              f"  {exc}\n"
              "  It is not rebuilt, because it may hold digests that no commit has yet.\n"
              "  Restore the file. Settle a merge conflict by keeping the digests of both sides.",
              file=sys.stderr)
        return 1

    merged = merged_block(spec, held)
    if args.check:
        if held != merged:
            print(f"{title} is stale — run tools/gen_{spec.label}_history.py", file=sys.stderr)
            return 1
        print(f"{title} is current.")
        return 0

    fresh = {
        "schema_version": 1,
        "generated_on": datetime.datetime.now().astimezone().date().isoformat(),
        **spec.header,
        spec.block: merged,
    }
    counts = f"{len(merged)} {spec.block}, {sum(map(len, merged.values()))} distinct bodies"
    if doc is not None and doc | {"generated_on": fresh["generated_on"]} == fresh:
        print(f"{title} is current — {counts}")
        return 0
    spec.path.parent.mkdir(parents=True, exist_ok=True)
    spec.path.write_text(json.dumps(fresh, indent=2) + "\n", encoding="utf-8")
    print(f"wrote {spec.path} — {counts}")
    return 0
