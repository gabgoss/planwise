#!/usr/bin/env python3
"""Doctor's Lesson Scripts stage — read-only, advisory.

`run_lesson_scripts_stage(cfg)` runs `lesson_scripts.check_lesson_scripts` in
process and prints its lines verbatim: each drift line, then the summary line. With
no readable config, or no lessons folder, it prints one line and checks nothing.

The stage holds no check of its own. It asks no question, writes no file and offers
no fix. The caller wraps the stage, so an exception never changes doctor's exit
status.
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from doctor_audits import _load_project_config
from lesson_scripts import check_lesson_scripts


def run_lesson_scripts_stage(cfg) -> None:
    """Print the drift between lessons and their script folders. Read-only."""
    config, load_error = _load_project_config(cfg)
    if config is None:
        print(f"Config not loaded ({' '.join(str(load_error).split())}); no lesson script to check.")
        return
    lessons_dir = config.get("_lessons_dir")
    if lessons_dir is None or not Path(lessons_dir).is_dir():
        print("No lessons folder; no lesson script to check.")
        return
    lines, _drift = check_lesson_scripts(config)
    for line in lines:
        print(line)
