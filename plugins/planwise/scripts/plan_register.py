"""The `register` command of `plan_build.py`: register a plan before any task file exists.

`plan_build.py` documents the command line and the report. With one or more source flags, the
command first freezes the person's request in the bodies folder, through `capture` of
`release_review.py`. The command then writes the plan folder, the Design Document, a stub
Master Plan and the build manifest, and runs the index gate. The stub names the requirements
copy on its `**Requirements:**` line. It reads `none` when the call names no source, and when
the config switches the release review off.

Every refusal comes before the first write, so a refused run writes nothing. Three refusals
belong to the copy: `--folder` or `--supersede` with no source flag, a `-` that is not one typed
request, and a capture that refuses. A `refused source:` line then names each source that cannot
be used. A run with the same sources takes the copy that exists, so a failed registration can run
again. No run deletes a copy: `--supersede` renames the one of an unfinished attempt.

The manifest lists the stub and no other file. A later `build` into the plan folder then
finds the manifest, sees the stub unchanged, and replaces it with the built Master Plan.
The Design Document and the requirements copy are not built files, so the manifest never
lists them, and `build` leaves them alone.
"""

import datetime
import sys
from pathlib import Path

sys.dont_write_bytecode = True  # a direct import must not grow scripts/__pycache__
sys.path.insert(0, str(Path(__file__).resolve().parent))

import plan_build as pb
import scaffold_plan as sp
from constants import PLAN_DECISIONS_DIRNAME

# The fixed first line of a plan-mode file. `{chain}` is the chain id. With --plan-mode-file,
# the first non-blank line of the design source must equal this line, or the run refuses.
PLAN_MODE_FIRST_LINE = "> /planwise plan continues when this session leaves plan mode. Chain: {chain}"

BODIES_ROOT = "Plan-Build"  # the bodies folder of plan X is {plans_dir}/Plan-Build/X/

# Sibling folders of the plans folder that hold no plan, so a plan may not take their name.
# Each name is restated here, because importing its owner would load a run driver:
#   Plan-Build   BODIES_ROOT above, the bodies folders
#   Plan-Chains  CHAINS_DIRNAME in plan_chain.py, the chain state files
#   Plan-Runs    RUNS_DIRNAME in auto_run.py, the run state files
# The decision ledger folder is imported, not restated, because constants.py loads nothing.
RESERVED_FOLDERS = (BODIES_ROOT, "Plan-Chains", "Plan-Runs", PLAN_DECISIONS_DIRNAME)


def stub_name(abbrev):
    """The Master Plan path, relative to the plan folder, that `build` renders for a Standard plan."""
    return f"{abbrev}-Master-Plan.md"


def stub_text(plan_name, abbrev, date, requirements="none"):
    """A Master Plan stub: the status the plans index reads, the path of the requirements copy, and
    a link to the Design Document."""
    return (f"# {plan_name} - Master Plan\n\n"
            f"**Status:** PLANNING\n"
            f"**Created:** {date}\n"
            f"**Last Updated:** {date}\n"
            f"**Requirements:** {requirements}\n\n"
            "This plan is registered and not built yet. The next `build` replaces this file.\n\n"
            f"- [Design Document]({abbrev}-Design-Document.md) - the approved design\n")


def source_label(path):
    """The design source path for the `> Source:` line, with the home folder written as `~`."""
    full = Path(path).resolve()
    try:
        return "~/" + full.relative_to(Path.home().resolve()).as_posix()
    except ValueError:
        return full.as_posix()


def first_text_line(data):
    """The first non-blank line of `data`, without its line ending, or None."""
    for line in data.decode("utf-8-sig", errors="replace").splitlines():
        if line.strip():
            return line.rstrip()
    return None


def line_ending(data):
    """The line ending of the first line of `data`: CRLF when it ends in one, else LF (LF too when no line ends)."""
    end = data.find(b"\n")
    return b"\r\n" if end > 0 and data[end - 1:end] == b"\r" else b"\n"


def plan_name_refusal(name, plans_dir, caps):
    """The one REFUSED line for a plan name that no plan may have, whatever its abbreviation, or None."""
    if not name or "/" in name or "\\" in name or name in (".", ".."):
        return (f"REFUSED: --plan-name {name} is not one folder name. "
                "Fix: pass a name with no / or \\ that is not . or .., such as OrchardLedger.")
    reserved = next((r for r in RESERVED_FOLDERS if r.casefold() == name.casefold()), None)
    if reserved:
        return (f"REFUSED: --plan-name {name} is reserved, because {plans_dir / reserved} holds no plan. "
                "Fix: pass another plan name.")
    if len(name) > caps["folder_max"]:
        return (f"REFUSED: --plan-name {name} is {len(name)} characters, over the folder_max cap of "
                f"{caps['folder_max']}. Fix: pass a shorter plan name, or raise folder_max in the config's "
                "plan_names block.")
    return None


def name_refusal(args, plans_dir, caps, root):
    """The one REFUSED line for a plan name or abbreviation that register may not write from, or None.

    The abbreviation takes the spec loader's rule, and the caps are the `plan_names` caps that
    `build` enforces: the plan folder name is a folder name, and each written path is measured
    from the project root the way `build` measures its generated paths.
    """
    name, abbrev = args.plan_name, args.abbrev
    refused = plan_name_refusal(name, plans_dir, caps)
    if refused:
        return refused
    if not sp.ABBREV_RE.match(abbrev):
        return (f"REFUSED: --abbrev {abbrev} is not a plan abbreviation, which must be 2-6 of A-Z and 0-9, "
                "letter first. Fix: pass the abbreviation the plan's spec will carry, such as QZX.")
    paths = [f"{name}/{abbrev}-Design-Document.md", f"{name}/{stub_name(abbrev)}",
             f"{BODIES_ROOT}/{name}/{abbrev}-build-manifest.json"]
    prefix, measured = sp.repo_prefix(plans_dir, root)
    over = sp.over_cap_paths(paths, prefix, caps["path_max"])
    if over:
        path, size = max(over, key=lambda hit: hit[1])
        where = "from the project root" if measured else "inside the plans folder only, because it is outside the project root"
        return (f"REFUSED: {len(over)} path(s) register would write are over the path_max cap of "
                f"{caps['path_max']}, the longest {path} at {size} characters, measured {where}. "
                "Fix: pass a shorter plan name, or raise path_max in the config's plan_names block.")
    return None


def collision_refusal(folder, manifest):
    """The REFUSED line for a plan folder that holds files or a build manifest that exists, or None."""
    if folder.exists() and (not folder.is_dir() or any(folder.iterdir())):
        return (f"REFUSED: {folder} holds files. "
                "Fix: pass a new plan name, or move the files out of the folder.")
    if manifest.exists():
        return (f"REFUSED: {manifest} already exists, so the plan is registered. "
                "Fix: run `build` into the plan folder, or pass a new plan name.")
    return None


def refusal(args, folder, manifest, source):
    """The one REFUSED line of a run that may not write, or None."""
    collision = collision_refusal(folder, manifest)
    if collision:
        return collision
    try:
        data = source.read_bytes()
    except OSError:
        data = None
    if data is None or not data.strip():
        return (f"REFUSED: the design source {source} is missing or empty. "
                "Fix: pass the path of a design file that holds text.")
    if args.plan_mode_file:
        expected = PLAN_MODE_FIRST_LINE.format(chain=args.chain)
        if first_text_line(data) != expected:
            return (f"REFUSED: the first non-blank line of {source} is not the plan-mode line for chain "
                    f"{args.chain} (--plan-mode-file). Fix: open the file with the line `{expected}`.")
    return None


def source_refusal(args):
    """The REFUSED line for source flags that name no usable set of sources, or None."""
    extra = "--folder" if args.folder else "--supersede" if args.supersede else None
    if extra and not args.sources:
        return (f"REFUSED: {extra} needs a source of the requirements copy. Fix: pass --request-file, --design-file, "
                f"--design-is-request or --item-file, or drop {extra}.")
    if [kind for kind, path in args.sources or [] if path == "-"] not in ([], ["request"]):
        return "REFUSED: `-` stands for one typed request. Fix: pass it once, with --request-file."
    return None


def freeze_request(args, bodies, config, date):
    """(path of the requirements copy or None, report lines). Raises `CaptureRefused`."""
    from release_review import capture

    if not args.sources:
        return None, ["none, because the call names no source"]
    # A design source with no path is the --design file. `-` is the text on standard input.
    sources = [(kind, args.design if path is None else sys.stdin.buffer.read() if path == "-" else path)
               for kind, path in args.sources]
    return capture(bodies, args.abbrev, None, sources, config, date=date, folders=args.folder,
                   supersede=args.supersede)


def cmd_register(args):
    from config_loader import load_config
    from release_review import CaptureRefused

    try:
        if not Path(args.config).is_file():
            raise OSError("not a file")
        config = load_config(config_path=Path(args.config))
        plans_dir = Path(config["_plans_dir"])
    except Exception as exc:  # noqa: BLE001 - any unreadable config refuses before a write
        print(f"REFUSED: cannot read --config {args.config} ({type(exc).__name__}: {exc}). "
              "Fix: pass the project's config file.")
        print("exit=2")
        return 2
    line = name_refusal(args, plans_dir, pb.name_caps(args), sp.config_root(args.config))
    folder = plans_dir / args.plan_name
    bodies = plans_dir / BODIES_ROOT / args.plan_name
    manifest = bodies / f"{args.abbrev}-build-manifest.json"
    source = Path(args.design)
    line = line or refusal(args, folder, manifest, source) or source_refusal(args)
    date = args.date or datetime.datetime.now().astimezone().date().isoformat()
    frozen, captured = None, []
    if not line:
        try:
            frozen, captured = freeze_request(args, bodies, config, date)
        except CaptureRefused as exc:
            for detail in exc.details:
                print(detail)
            line = (f"REFUSED: the requirements capture refused: {exc}. "
                    "Fix: do what the reason says, or correct a wrong path, then run register again.")
    if line:
        print(line)
        print("exit=2")
        return 2
    requirements = f"../{BODIES_ROOT}/{args.plan_name}/{frozen.name}" if frozen else "none"
    copy = folder / f"{args.abbrev}-Design-Document.md"
    stub = folder / stub_name(args.abbrev)
    try:
        data = source.read_bytes()
        # A UTF-8 byte order mark is an encoding mark, not text: after the header it would sit mid-file.
        data = data.removeprefix(b"\xef\xbb\xbf")
        folder.mkdir(parents=True, exist_ok=True)
        bodies.mkdir(parents=True, exist_ok=True)
        eol = line_ending(data)
        header = f"> Source: {source_label(source)}, copied {date}".encode() + eol + eol
        copy.write_bytes(header + data)
        stub.write_bytes(stub_text(args.plan_name, args.abbrev, date, requirements).encode("utf-8"))
        pb.store_manifest(manifest, {stub.name: pb.file_hash(stub)}, {})
    except OSError as exc:
        reason = " ".join(f"{type(exc).__name__}: {exc}".split())
        # The refusals proved the plan folder empty and the manifest absent, so a file here is this run's.
        # The requirements copy is no partial file: it is whole, and the next run takes it.
        kept = f" Keep the requirements copy {frozen}, and pass the same sources again." if frozen else ""
        if any(path.exists() for path in (copy, stub, manifest)):
            print(f"FAILED: the registration stopped after a file write ({reason}). "
                  f"Fix: free the plans folder, remove the partial files, then re-run.{kept}")
        else:
            print(f"FAILED: the registration wrote no file{' but the requirements copy' if frozen else ''} ({reason}). "
                  f"Fix: free the plans folder, then re-run.{kept}")
        print("exit=3")
        return 3
    print(f"registered {args.plan_name} ({args.abbrev}) at {folder}")
    for path in (copy, stub, manifest):
        print(f"WROTE: {path}")
    for text in captured:
        print(f"requirements: {text}")
    try:
        gate = ("index", *pb.gate_index(args.config, args.skip_index, args.abbrev, folder))
    except Exception as exc:  # noqa: BLE001 - a gate that raises is a finding, as in `build`
        reason = " ".join(f"{type(exc).__name__}: {exc}".split())
        gate = ("index", "finding", "crashed=1", [f"the gate raised {reason[:300]}"])
    pb.print_gates([gate], 1)
    code = 0 if gate[1] in ("ok", "skipped") else 1
    print(f"exit={code}")
    return code
