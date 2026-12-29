"""upgrade_preflight: the upgrade card, its branches, its NEXT block and the read-only proof.

Every project is built by tests/upgrade_card_project.py from this repo's own plugin tree, inside
`tmp_path`. `_isolate` below patches the CLI-version probe, so no init starts `claude`.
"""
import json
import shlex
import subprocess
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))

import config_gen
import config_loader
import detect_verify_commands
import doctor_cli
import doctor_probes
import install_check
import set_verify_commands
import upgrade_card_project as ucp
import upgrade_preflight
import upgrade_run

BEGIN, END, HEREDOC = upgrade_preflight.BEGIN, upgrade_preflight.END, upgrade_preflight.HEREDOC
GH_OK = {"path": "/usr/bin/gh", "note": "", "version": "2.0", "authenticated": True, "timed_out": False}
DIVERGED = [name for name, *_rest in ucp.DIVERGENCES]


@pytest.fixture(autouse=True)
def _isolate(_isolated_home, monkeypatch):
    ucp.isolate(monkeypatch)


def run_card(capsys, root, *flags) -> str:
    capsys.readouterr()
    assert upgrade_preflight.run(["upgrade", "--project-root", str(root), *flags]) == 0
    return capsys.readouterr().out


def table_rows(card: str) -> dict:
    rows = {}
    for line in card.splitlines():
        cells = [c.strip() for c in line.strip("|").split("|")]
        if line.startswith("| ") and len(cells) == 5 and cells[0].endswith(".md"):
            rows[cells[0]] = cells
    return rows


def next_block(card: str) -> str:
    return card[card.index("\nNEXT\n"):]


def run_line(card: str) -> str:
    return next(line for line in card.splitlines() if line.startswith("python -B ") and "upgrade_run.py" in line)


def heredoc_document(card: str) -> str:
    lines = card.splitlines()
    head = lines.index(run_line(card))
    return lines[head + 1]


def tree_and_home(root: Path) -> tuple:
    return ucp.hash_tree(root), ucp.hash_tree(Path.home())


def test_card_markers_and_rows(tmp_path, capsys):
    card = run_card(capsys, ucp.make_project(tmp_path))
    lines = card.splitlines()
    assert lines[0] == BEGIN and lines[-1] == END
    assert f"pair: {ucp.PAIR}  branch: upgrade" in card
    assert f"Diverged rules ({len(DIVERGED)}):" in card
    assert "| filename | set | installed_sha256 | inline | agent |" in card
    rows = table_rows(card)
    assert sorted(rows) == sorted(DIVERGED)
    assert all(cells[1] == "installed" for cells in rows.values())
    assert len(card) < 30000


def test_row_sha_equals_installed_hash(tmp_path, capsys):
    root = ucp.make_project(tmp_path)
    card = run_card(capsys, root)
    shas = dict(item.split("=", 1) for item in next(
        line for line in card.splitlines() if line.startswith("shas: "))[len("shas: "):].split())
    assert sorted(shas) == sorted(DIVERGED)
    rows = table_rows(card)
    for name, sha in shas.items():
        assert sha == ucp.installed_sha(root / ucp.RULES / name)
        assert rows[name][2] == f"{sha[:4]}…{sha[-4:]}"


def test_diverged_rows_takes_sha_from_row(tmp_path, monkeypatch):
    root = ucp.make_project(tmp_path)
    cfg = upgrade_preflight.build_cfg(upgrade_preflight.resolve_config(root)[1], root)
    real = doctor_cli._list_diverged_rows(cfg)
    marker = "f" * 64  # not the hash of any file: only the row can supply it
    monkeypatch.setattr(doctor_cli, "_list_diverged_rows", lambda c: [dict(r, installed_sha256=marker) for r in real])
    rows = upgrade_preflight.diverged_rows(cfg)
    assert [r["filename"] for r in rows] == [r["filename"] for r in real] and len(rows) == len(DIVERGED)
    assert {r["installed_sha256"] for r in rows} == {marker}


def test_inline_verdicts_and_agent_flag(tmp_path, capsys):
    rows = table_rows(run_card(capsys, ucp.make_project(tmp_path)))
    assert [(rows[n][3], rows[n][4]) for n, *_rest in ucp.DIVERGENCES] == \
        [(inline, agent) for _n, _t, inline, agent in ucp.DIVERGENCES]
    assert {cells[4] for cells in rows.values()} == {"yes", "no"}  # the agent column is exercised both ways


def test_earlier_pair_transfers(tmp_path, capsys):
    root = ucp.make_project(tmp_path)
    assert "Earlier-pair transfers (0):" in run_card(capsys, root)
    ucp.seed_transfer(root, ucp.EARLIER_PAIR, "rule-authoring.md", ucp.shipped("rule-authoring.md"),
                      source="rule-authoring.md")
    card = run_card(capsys, root)
    assert "Earlier-pair transfers (1):" in card
    assert f"{ucp.EARLIER_PAIR}/rule-authoring.md: now-upstream" in card


def test_run_normalises_router_argv(tmp_path, capsys):
    """The router passes empty strings and unexpanded `$name` placeholders; the card drops both."""
    root = ucp.make_project(tmp_path)
    plain = run_card(capsys, root)
    capsys.readouterr()
    assert upgrade_preflight.run(["upgrade", "", "$flag1", "  ", "--project-root", str(root), "$flag2"]) == 0
    assert capsys.readouterr().out == plain
    assert upgrade_preflight.run(["", "$sub", "--project-root", str(root)]) == 0
    assert capsys.readouterr().out == plain


def test_read_only_proof_pre_upgrade(tmp_path, capsys):
    root = ucp.make_project(tmp_path)
    before = tree_and_home(root)
    assert len(before[0]) > 10 and before[1]  # the walk sees the project and the home settings file
    assert BEGIN in run_card(capsys, root)
    assert tree_and_home(root) == before


def test_read_only_proof_discriminates(tmp_path, capsys):
    root = ucp.make_project(tmp_path)
    before = ucp.hash_tree(root)
    run_card(capsys, root)
    assert ucp.hash_tree(root) == before
    ucp.config_path(root).write_text("changed\n", encoding="utf-8")
    assert ucp.hash_tree(root) != before


def test_read_only_proof_up_to_date_runs_every_report(tmp_path, capsys, monkeypatch):
    root = ucp.make_up_to_date(tmp_path)
    monkeypatch.setattr(doctor_probes, "_gh_environment", lambda: dict(GH_OK))
    calls = []
    real = upgrade_preflight._run_script

    def spy(argv, extra_env=None):
        calls.append([Path(a).name for a in argv[2:]])
        return real(argv, extra_env)

    monkeypatch.setattr(upgrade_preflight, "_run_script", spy)
    before = tree_and_home(root)
    card = run_card(capsys, root)
    assert tree_and_home(root) == before
    assert "feedback_enabled: enabled" in card  # the up-to-date proof needs posting on
    assert "Nothing to do" in card  # every report ran and passed
    flags = {(c[0], c[-1]) for c in calls}
    assert flags == {("migrate_backlog_index.py", "--report"), ("migrate_lessons_index.py", "--report"),
                     ("generate_plans_index.py", "--json"), ("index_shape_preflight.py", "--questions"),
                     ("generate_lessons_index.py", "--json")}
    assert len(calls) == 6  # the questions report runs once for the card and once for the no-op proof
    assert all("--check" in c for c in calls if c[0] in ("generate_plans_index.py", "generate_lessons_index.py"))


def test_user_settings_line(tmp_path, capsys, monkeypatch):
    root = ucp.make_project(tmp_path)
    home = (Path.home() / ".claude" / "settings.json").as_posix()
    # `_isolate` exports CLAUDE_CONFIG_DIR, and a set variable gets its own label. The home label needs it unset.
    assert f"user settings: {home} (step 2: CLAUDE_CONFIG_DIR settings)" in run_card(capsys, root)
    monkeypatch.delenv("CLAUDE_CONFIG_DIR")
    assert f"user settings: {home} (step 2: home settings)" in run_card(capsys, root)
    flag = (tmp_path / "elsewhere" / "settings.json").as_posix()
    card = run_card(capsys, root, "--user-settings", flag)
    assert f"user settings: {flag} (step 1: --user-settings flag)" in card
    assert f'--user-settings "{flag}"' in run_line(card)


def test_missing_config_fallback(tmp_path, capsys):
    root = ucp.make_no_config(tmp_path)
    out = run_card(capsys, root)
    lines = [line for line in out.splitlines() if line.strip()]
    assert len(lines) == 1
    assert lines[0].startswith(f"PLANWISE_UPGRADE_FALLBACK: config.yaml not found at {root.resolve().as_posix()}/config.yaml")
    assert BEGIN not in out and END not in out and "NEXT" not in out


def test_branch_repoint(tmp_path, capsys):
    root = ucp.make_project(tmp_path, name="repoint", pinned=ucp.TO)
    ucp.edit_config(root, r"^plugin_root: .*$", f'plugin_root: "{(tmp_path / "old-cache").as_posix()}"')
    card = run_card(capsys, root)
    assert "branch: repoint" in card
    assert "yes" in {cells[4] for cells in table_rows(card).values()}  # an agent row exists...
    assert "rule-comparator" not in card  # ...and a repoint still spawns no comparator


def test_branch_downgrade(tmp_path, capsys):
    card = run_card(capsys, ucp.make_downgrade(tmp_path))
    assert "branch: downgrade" in card and "--allow-downgrade" in run_line(card)
    assert "read handlers/upgrade.md, Step 1" in next_block(card)
    assert "handlers/full" not in card and "full-handler" not in card


def test_up_to_date_noop_next(tmp_path, capsys, monkeypatch):
    root = ucp.make_up_to_date(tmp_path)
    assert "Nothing to do" not in run_card(capsys, root)  # control: gh absent is a pending offer
    monkeypatch.setattr(doctor_probes, "_gh_environment", lambda: dict(GH_OK))
    card = run_card(capsys, root)
    assert "branch: up-to-date" in card and "feedback_enabled: enabled" in card
    assert f'Nothing to do. Report: "Plugin version: {ucp.TO} — already up to date."' in card
    assert "upgrade_run.py" not in card


def test_pre_upgrade_noop_false_with_reason(tmp_path, capsys):
    root = ucp.make_project(tmp_path)
    card = run_card(capsys, root)
    assert "Nothing to do" not in card and "upgrade_run.py" in card
    config_path = ucp.config_path(root)
    ok, reason, argvs = upgrade_preflight.noop_proof("upgrade", [], {}, config_path, {}, "project")
    assert (ok, argvs) == (False, [])
    assert reason == "branch is upgrade, not up-to-date"
    ok, reason, _ = upgrade_preflight.noop_proof("up-to-date", [{"filename": "x"}], {}, config_path, {}, "project")
    assert not ok and "diverged" in reason


def test_next_block_literal_verdict_stdin_form(tmp_path, capsys):
    block = next_block(run_card(capsys, ucp.make_project(tmp_path)))
    assert f"--verdicts-stdin <<'{HEREDOC}'" in block
    assert f"\n{HEREDOC}\n" in block
    for field in ("installed_sha256", "source", "tolerated_fragments", "rationale"):
        assert f'"{field}"' in block


def test_heredoc_fallback_names_verdicts_file(tmp_path, capsys):
    fallback = "`--verdicts-file {path}` instead of `--verdicts-stdin`"
    assert fallback in next_block(run_card(capsys, ucp.make_project(tmp_path)))
    no_agent = ucp.make_project(tmp_path, name="no-agent",
                                diverged=[d for d in ucp.DIVERGENCES if d[3] == "no"])
    card = run_card(capsys, no_agent)
    assert {cells[4] for cells in table_rows(card).values()} == {"no"}
    assert "--verdicts-file" not in card and "--verdicts-stdin" not in card


def test_token_saver_question_only_when_off(tmp_path, capsys):
    off = run_card(capsys, ucp.make_project(tmp_path))
    assert "token_saver: off" in off and "Token Saver question:" in next_block(off)
    assert "--token-saver" not in run_line(off)
    on = run_card(capsys, ucp.make_project(tmp_path, name="on", token_saver=True))
    assert "token_saver: on" in on and "Token Saver question" not in on
    assert "--token-saver" in run_line(on)


def test_comparator_count_rule_in_next(tmp_path, capsys):
    block = next_block(run_card(capsys, ucp.make_project(tmp_path)))
    assert upgrade_preflight.COMPARATOR_LINE in block
    assert "omit the line when the comparator step did not run" in block


def test_card_has_no_version_notice(tmp_path, capsys):
    for root in (ucp.make_project(tmp_path), ucp.make_up_to_date(tmp_path)):
        lines = run_card(capsys, root).splitlines()
        assert lines[1].startswith("UPGRADE CARD")
        assert not any(line.startswith("planwise:") for line in lines)


def test_posting_notice_on_upgrade_branch_when_enabled(tmp_path, capsys):
    lines = run_card(capsys, ucp.make_project(tmp_path)).splitlines()
    assert any("branch: upgrade" in line for line in lines)
    header = next(i for i, line in enumerate(lines) if "feedback_enabled: enabled" in line)
    assert lines[header + 1] == upgrade_preflight.FEEDBACK_POSTING_NOTICE
    assert lines.count(upgrade_preflight.FEEDBACK_POSTING_NOTICE) == 1
    assert lines[1].startswith("UPGRADE CARD")
    assert upgrade_preflight.FEEDBACK_POSTING_NOTICE == (
        "feedback posting: on — Auto Mode, backlog loop and harvest runs post without asking; "
        "set feedback.enabled: false to stop")


def test_no_posting_notice_when_posting_off(tmp_path, capsys):
    root = ucp.make_project(tmp_path, name="posting-off")
    ucp.edit_config(root, *POSTING_OFF)
    card = run_card(capsys, root)
    assert "branch: upgrade" in card and "feedback_enabled: disabled" in card
    assert "feedback posting: on" not in card
    ucp.edit_config(root, r"^  enabled: false\n", "")
    card = run_card(capsys, root)
    assert "feedback_enabled: absent" in card and "feedback posting: on" not in card


def test_no_posting_notice_on_up_to_date(tmp_path, capsys, monkeypatch):
    root = ucp.make_up_to_date(tmp_path)
    monkeypatch.setattr(doctor_probes, "_gh_environment", lambda: dict(GH_OK))
    card = run_card(capsys, root)
    assert "branch: up-to-date" in card and "feedback_enabled: enabled" in card
    assert "feedback posting: on" not in card


def test_migration_questions_block(tmp_path, capsys):
    assert "Migration questions (0):" in run_card(capsys, ucp.make_project(tmp_path))
    card = run_card(capsys, ucp.make_project(tmp_path, name="asked", diverged=(), question=True))
    assert "Migration questions (1):" in card
    assert "backlog [reciprocal-edge]:" in card
    assert "the Token Saver question and every migration question listed above" in next_block(card)
    words = shlex.split(run_line(card).split(" <<", 1)[0])
    assert "--answers-json" in words and "--verdicts-stdin" in words
    entries, answers, error = upgrade_run.parse_stdin(heredoc_document(card), True)
    assert (entries, error) == ([], "")
    assert list(answers) == ["edge_drops"] and answers["edge_drops"]  # keyed by answer kind, not question id


DROP_DRAFTS = (r"^  drafts: notify\n", "")
POSTING_OFF = (r"^  enabled: true", "  enabled: false")


def test_feedback_questions_only_when_drafts_key_absent(tmp_path, capsys):
    kept = run_card(capsys, ucp.make_project(tmp_path))
    assert "feedback_drafts: set" in kept and "feedback_enabled: enabled" in kept
    assert "Feedback drafts question:" not in kept and "Feedback posting question:" not in kept
    assert "--feedback-drafts" not in kept and "--feedback-enabled" not in kept
    root = ucp.make_project(tmp_path, name="nodrafts")
    ucp.edit_config(root, *DROP_DRAFTS)
    card = run_card(capsys, root)
    assert "feedback_drafts: absent" in card and "feedback_enabled: enabled" in card
    block = next_block(card)
    assert f"Feedback drafts question: {upgrade_preflight.FEEDBACK_DRAFTS_QUESTION}" in block
    assert "Feedback posting question:" not in block  # posting is on: the drafts question stands alone
    assert "--feedback-drafts {value}" in block and "--feedback-enabled" not in block
    assert upgrade_preflight.UNATTENDED_POSTING_ON in block
    assert "Unattended: add neither" not in block
    assert "--feedback-drafts" not in run_line(card)  # the model adds the flags from the answers


def test_feedback_posting_question_recommends_yes():
    question = upgrade_preflight.FEEDBACK_ENABLED_QUESTION
    assert '"Yes (Recommended)"' in question and '"No"' in question
    assert question.index('"Yes (Recommended)"') < question.index('"No"')
    assert "recommended" not in question.replace("(Recommended)", "")


@pytest.mark.parametrize("handler", ["upgrade.md", "init.md"])
def test_feedback_posting_question_handlers_carry_the_constant_verbatim(handler):
    text = (Path(__file__).resolve().parent.parent / "plugins" / "planwise" / "handlers" / handler).read_text(
        encoding="utf-8")
    assert upgrade_preflight.FEEDBACK_ENABLED_QUESTION in text


def test_feedback_questions_merge_under_the_question_limit(tmp_path, capsys):
    root = ucp.make_project(tmp_path, name="merged", diverged=(), question=True)
    ucp.edit_config(root, *DROP_DRAFTS)
    ucp.edit_config(root, *POSTING_OFF)
    block = next_block(run_card(capsys, root))
    assert ("Ask one AskUserQuestion with the Token Saver question and the feedback drafts question and the "
            "feedback posting question and every migration question listed above") in block  # 1 + 1 + 1 + 1 = 4
    steps = upgrade_preflight.question_steps
    assert steps(False, [("backlog", {})] * 2, "absent", "absent")[0].startswith(
        "Ask the Token Saver question and the feedback drafts question and the feedback posting question in one ")
    assert steps(False, [("backlog", {})] * 2, "absent")[0].startswith(
        "Ask one AskUserQuestion with the Token Saver question and the feedback drafts question and every ")
    assert steps(True, [], "no-block")[0] == "Ask one AskUserQuestion with the feedback drafts question."
    assert steps(True, [], "set", "disabled")[0] == "Ask one AskUserQuestion with the feedback posting question."
    assert steps(True, [], "no-block", "absent")[0] == (
        "Ask one AskUserQuestion with the feedback drafts question and the feedback posting question.")
    assert steps(True, [], "set") == []


def test_feedback_drafts_header_states(tmp_path, capsys):
    root = ucp.make_project(tmp_path, name="noblock")
    ucp.edit_config(root, r"^feedback:$", "unrelated_block:")  # the block is renamed away: no `feedback` key
    card = run_card(capsys, root)
    assert "feedback_drafts: no block" in card
    assert "Feedback drafts question:" in next_block(card)


def test_absent_drafts_key_breaks_noop_proof(tmp_path, capsys, monkeypatch):
    root = ucp.make_up_to_date(tmp_path)
    monkeypatch.setattr(doctor_probes, "_gh_environment", lambda: dict(GH_OK))
    control = run_card(capsys, root)
    assert "Nothing to do" in control and "feedback_enabled: enabled" in control  # control: the untouched project
    ucp.edit_config(root, *DROP_DRAFTS)
    card = run_card(capsys, root)
    assert "Nothing to do" not in card and "feedback_drafts: absent" in card
    config_path, config = upgrade_preflight.resolve_config(root.resolve())
    ok, reason, argvs = upgrade_preflight.noop_proof("up-to-date", [], config, config_path, {}, "project")
    assert (ok, reason, argvs) == (False, "config has no feedback.drafts key", [])


def posting_off_up_to_date(tmp_path, monkeypatch) -> Path:
    """An up-to-date project with `feedback.drafts: notify`, `feedback.enabled: false` and gh ok."""
    root = ucp.make_up_to_date(tmp_path)
    monkeypatch.setattr(doctor_probes, "_gh_environment", lambda: dict(GH_OK))
    ucp.edit_config(root, *POSTING_OFF)
    return root


def test_posting_question_while_enabled_is_not_true(tmp_path, capsys, monkeypatch):
    card = run_card(capsys, posting_off_up_to_date(tmp_path, monkeypatch))
    assert "branch: up-to-date" in card and "feedback_drafts: set" in card and "feedback_enabled: disabled" in card
    assert "Nothing to do" not in card
    assert f"Feedback posting question: {upgrade_preflight.FEEDBACK_ENABLED_QUESTION}" in next_block(card)
    assert "upgrade_run.py" in run_line(card)  # the run command carries the answer as a flag


def test_posting_only_card_has_no_drafts_question(tmp_path, capsys, monkeypatch):
    block = next_block(run_card(capsys, posting_off_up_to_date(tmp_path, monkeypatch)))
    assert "Feedback drafts question:" not in block and "--feedback-drafts {value}" not in block
    assert "and the feedback posting question." in block
    assert "On Yes to posting, add `--feedback-enabled`. On No, add `--no-feedback-enabled`." in block


def test_enabled_true_up_to_date_is_nothing_to_do(tmp_path, capsys, monkeypatch):
    root = ucp.make_up_to_date(tmp_path)
    monkeypatch.setattr(doctor_probes, "_gh_environment", lambda: dict(GH_OK))
    card = run_card(capsys, root)
    assert "feedback_enabled: enabled" in card and "Feedback posting question:" not in card
    assert f'Nothing to do. Report: "Plugin version: {ucp.TO} — already up to date."' in card


def test_unattended_line_adds_feedback_enabled_when_absent():
    lines = upgrade_preflight.question_steps(True, [], "set", "absent")
    assert f"  {upgrade_preflight.UNATTENDED_POSTING_ABSENT}" in lines
    assert upgrade_preflight.UNATTENDED_POSTING_ABSENT.startswith(
        "Unattended: add --feedback-enabled (Auto Mode infers posting on) and no --feedback-drafts;")
    assert not any("feedback.enabled: false stays" in line for line in lines)


def test_unattended_line_keeps_explicit_false():
    """Auto Mode infers posting on for an absent key only; an explicit false stays, and the next interactive
    upgrade asks again."""
    for state in ("disabled", "unreadable"):
        lines = upgrade_preflight.question_steps(True, [], "set", state)
        unattended = [line for line in lines if line.strip().startswith("Unattended:")]
        assert unattended == [f"  {upgrade_preflight.UNATTENDED_POSTING_KEPT}"], state
        assert "add no --feedback-enabled" in unattended[0] and "feedback.enabled: false stays" in unattended[0]
        assert "Unattended: add --feedback-enabled" not in unattended[0]


def test_feedback_enabled_header_states(tmp_path, capsys):
    root = ucp.make_project(tmp_path, name="posting")
    assert "feedback_enabled: enabled" in run_card(capsys, root)
    ucp.edit_config(root, *POSTING_OFF)
    assert "feedback_enabled: disabled" in run_card(capsys, root)
    ucp.edit_config(root, r"^  enabled: false\n", "")
    card = run_card(capsys, root)
    assert "feedback_enabled: absent" in card
    assert upgrade_preflight.UNATTENDED_POSTING_ABSENT in next_block(card)


@pytest.mark.parametrize("block", ["lesson_statuses:\n- documented\n- promoted", "lesson_statuses: [documented, promoted]"])
def test_a_missing_lesson_status_breaks_the_noop_proof(tmp_path, capsys, monkeypatch, block):
    """The lessons scripts send the user to the upgrade for a missing status, so the card must run the writer."""
    root = ucp.make_up_to_date(tmp_path)
    monkeypatch.setattr(doctor_probes, "_gh_environment", lambda: dict(GH_OK))
    assert "Nothing to do" in run_card(capsys, root)  # control: the untouched project
    config_path = ucp.config_path(root)
    text = config_path.read_text(encoding="utf-8")
    shipped = config_gen.extract_top_level_block(text, "lesson_statuses")
    listed = shipped[shipped.index("\nlesson_statuses:") + 1:]
    config_path.write_text(text.replace(listed, block, 1), encoding="utf-8")
    card = run_card(capsys, root)
    assert "Nothing to do" not in card and "upgrade_run.py" in card
    config_path, config = upgrade_preflight.resolve_config(root.resolve())
    ok, reason, _ = upgrade_preflight.noop_proof("up-to-date", [], config, config_path, {}, "project")
    assert not ok and reason == "lesson_statuses lacks applied, rule, orphaned, superseded, discarded"


def test_noop_proof_reason_when_posting_off(tmp_path, capsys, monkeypatch):
    root = posting_off_up_to_date(tmp_path, monkeypatch)
    config_path, config = upgrade_preflight.resolve_config(root.resolve())
    assert config["feedback"]["drafts"] == "notify" and config["feedback"]["enabled"] is False
    ok, reason, argvs = upgrade_preflight.noop_proof("up-to-date", [], config, config_path, {}, "project")
    assert (ok, reason, argvs) == (False, "feedback.enabled is not true", [])


def test_legacy_lessons_index_breaks_noop_proof(tmp_path, capsys, monkeypatch):
    """An up-to-date project whose lessons index is still hand-authored gets a run
    command, not "Nothing to do", so a re-run retries a failed lessons migration."""
    root = ucp.make_up_to_date(tmp_path)
    monkeypatch.setattr(doctor_probes, "_gh_environment", lambda: dict(GH_OK))
    control = run_card(capsys, root)
    assert "Nothing to do" in control and "feedback_enabled: enabled" in control  # control: the untouched project
    index = root / "planwise" / "LessonsLearned" / "00-Index-LessonsLearned.md"
    index.write_bytes(b"# Lessons Learned Index\n\n## Master Table\n\n| ID | Title |\n|---|---|\n")
    card = run_card(capsys, root)
    assert "Nothing to do" not in card and "upgrade_run.py" in card
    config_path, config = upgrade_preflight.resolve_config(root.resolve())
    ok, reason, _ = upgrade_preflight.noop_proof("up-to-date", [], config, config_path, {}, "project")
    assert (ok, reason) == (False, "lessons index shape is legacy, not generated")


WARNING ="! running copy is not the project's marketplace install"


def live_root(card: str) -> str:
    return card.split("plugin_root (live): ", 1)[1].splitlines()[0].strip()


def write_install_record(install_path: str) -> None:
    """A user-scope `planwise@fixture` install under the isolated CLAUDE_CONFIG_DIR."""
    plugins = Path.home() / ".claude" / "plugins"
    plugins.mkdir(parents=True, exist_ok=True)
    record = {"version": 2, "plugins": {"planwise@fixture": [
        {"scope": "user", "installPath": install_path, "version": ucp.TO, "lastUpdated": "2026-01-01T00:00:00Z"}]}}
    (plugins / "installed_plugins.json").write_text(json.dumps(record), encoding="utf-8")


def test_install_check_default_isolation_warns(tmp_path, capsys):
    """The isolated config dir holds no install record, so the card warns and NEXT relays it first."""
    card = run_card(capsys, ucp.make_project(tmp_path))
    assert "install_check: NOT_MARKETPLACE_INSTALL (installed_plugins.json is missing or unreadable)" in card
    assert WARNING in card
    assert "install planwise from its marketplace" in card  # no marketplace is recorded, so no command
    assert next_block(card).splitlines()[2] == upgrade_preflight.INSTALL_RELAY
    assert card.index("install_check: ") < card.index("Diverged rules")


def test_install_check_ok_prints_no_warning(tmp_path, capsys):
    root = ucp.make_project(tmp_path)
    write_install_record(live_root(run_card(capsys, root)))
    card = run_card(capsys, root)
    assert "install_check: OK (the running copy is this project's install)" in card
    assert WARNING not in card and upgrade_preflight.INSTALL_RELAY not in card


def test_install_check_wrong_install_names_the_command(tmp_path, capsys):
    root = ucp.make_project(tmp_path)
    write_install_record((tmp_path / "elsewhere" / "planwise").as_posix())
    card = run_card(capsys, root)
    assert "install_check: NOT_MARKETPLACE_INSTALL (the running copy is not the install" in card
    assert WARNING in card
    assert "Install: claude plugin install planwise@fixture --scope user" in card
    assert upgrade_preflight.INSTALL_RELAY in next_block(card)


def test_install_check_behind_marketplace_prints_no_warning(tmp_path, capsys):
    root = ucp.make_project(tmp_path)
    write_install_record(live_root(run_card(capsys, root)))
    clone = tmp_path / "clone"
    manifest = clone / "plugins" / "planwise" / ".claude-plugin"
    manifest.mkdir(parents=True)
    (manifest / "plugin.json").write_text(json.dumps({"version": ucp.newer_version(ucp.TO)}), encoding="utf-8")
    known = {"fixture": {"installLocation": str(clone), "lastUpdated": "2026-01-01T00:00:00Z"}}
    (Path.home() / ".claude" / "plugins" / "known_marketplaces.json").write_text(json.dumps(known), encoding="utf-8")
    card = run_card(capsys, root)
    assert "install_check: BEHIND_MARKETPLACE (the marketplace carries" in card
    assert WARNING not in card and upgrade_preflight.INSTALL_RELAY not in card


def test_install_check_failure_keeps_the_card(tmp_path, capsys, monkeypatch):
    def raising(*_args, **_kwargs):
        raise RuntimeError("bad install record")

    monkeypatch.setattr(install_check, "check", raising)
    card = run_card(capsys, ucp.make_project(tmp_path))
    lines = card.splitlines()
    assert lines[0] == BEGIN and lines[-1] == END
    assert upgrade_preflight.FALLBACK not in card
    assert "install_check: unavailable" in card and WARNING not in card


def test_gh_state_uses_shared_probe(monkeypatch):
    """gh_state reads doctor_probes._gh_environment and runs nothing itself, with or without gh on PATH."""
    which_calls = []
    monkeypatch.setattr(subprocess, "run", lambda *a, **k: pytest.fail(f"gh_state ran a process: {a}"))
    cases = [({"path": "/usr/bin/gh", "authenticated": True, "timed_out": False}, "ok"),
             ({"path": "/usr/bin/gh", "authenticated": False, "timed_out": False}, "unauthenticated"),
             ({"path": None, "authenticated": False, "timed_out": False}, "absent"),
             ({"path": "/usr/bin/gh", "authenticated": False, "timed_out": True}, "timed-out")]
    for on_path in ("/usr/bin/gh", None):
        monkeypatch.setattr("shutil.which", lambda name, *a, on_path=on_path, **k: which_calls.append(name) or on_path)
        for env, expected in cases:
            probes = []
            monkeypatch.setattr(doctor_probes, "_gh_environment",
                                lambda env=env, probes=probes: probes.append(1) or dict(env))
            assert upgrade_preflight.gh_state() == expected
            assert probes == [1]
    assert "gh" not in which_calls


VERIFY_PYPROJECT = '[tool.pytest.ini_options]\ntestpaths = ["tests"]\n\n[tool.ruff]\nline-length = 100\n'
DROP_VERIFY = (r"^  verify: \[\]\n", "")
FILL_VERIFY = (r"^  verify: \[\]", "  verify:\n    - make check")
VERIFY_ROW = {"command": "pytest", "kind": "test", "source": "pyproject.toml", "confidence": "high"}


@pytest.fixture
def tools_on_path(monkeypatch):
    """Every executable resolves, so the pyproject signals give high-confidence candidates."""
    monkeypatch.setattr(detect_verify_commands.shutil, "which", lambda name: f"/bin/{name}")


def verify_project(tmp_path, name="verify", **kwargs) -> Path:
    root = ucp.make_project(tmp_path, name=name, **kwargs)
    (root / "pyproject.toml").write_text(VERIFY_PYPROJECT, encoding="utf-8")
    return root


def writer_line(card: str) -> str:
    return next(line for line in card.splitlines() if "set_verify_commands.py" in line)


def test_verify_question_for_an_empty_list(tmp_path, capsys, tools_on_path):
    card = run_card(capsys, verify_project(tmp_path, token_saver=True))
    assert "build_commands.verify: empty    verify candidates: 2" in card
    block = next_block(card)
    assert "1. Ask one AskUserQuestion with the verify question." in block
    assert f"Verify question: {upgrade_preflight.VERIFY_QUESTION}" in block
    assert "- pytest (test, high confidence, from pyproject.toml)" in block
    assert "- ruff check . (lint, high confidence, from pyproject.toml)" in block
    assert "Unattended: choose the high-confidence candidates only (pytest, ruff check .)." in block
    assert writer_line(card).endswith("--command pytest --command 'ruff check .'")


def test_verify_question_for_an_absent_key(tmp_path, capsys, tools_on_path):
    root = verify_project(tmp_path, token_saver=True)
    ucp.edit_config(root, *DROP_VERIFY)
    card = run_card(capsys, root)
    assert "build_commands.verify: absent    verify candidates: 2" in card
    assert f"Verify question: {upgrade_preflight.VERIFY_QUESTION}" in next_block(card)
    assert "set_verify_commands.py" in next_block(card)


def test_no_verify_question_for_a_non_empty_list(tmp_path, capsys, tools_on_path):
    root = verify_project(tmp_path, token_saver=True)
    ucp.edit_config(root, *FILL_VERIFY)
    card = run_card(capsys, root)
    assert "build_commands.verify: set    verify candidates: 0" in card
    assert "Verify question:" not in card and "the verify question" not in card
    assert "set_verify_commands.py" not in card


def test_no_verify_question_when_the_detector_finds_nothing(tmp_path, capsys, tools_on_path):
    card = run_card(capsys, ucp.make_project(tmp_path, name="bare", token_saver=True))
    assert "build_commands.verify: empty    verify candidates: 0" in card
    assert "Verify question:" not in card and "set_verify_commands.py" not in card
    assert "Ask one AskUserQuestion" not in card


def test_verify_question_merges_with_the_migration_questions_under_the_limit(tmp_path, capsys, tools_on_path):
    root = verify_project(tmp_path, name="vmerge", token_saver=True, diverged=(), question=True)
    block = next_block(run_card(capsys, root))
    assert "Ask one AskUserQuestion with the verify question and every migration question listed above." in block


def test_verify_question_pushes_the_pre_writer_count_over_the_limit(tmp_path, capsys, tools_on_path):
    root = verify_project(tmp_path, name="vsplit", diverged=(), question=True)
    ucp.edit_config(root, *DROP_DRAFTS)
    ucp.edit_config(root, *POSTING_OFF)
    block = next_block(run_card(capsys, root))
    # Token Saver + drafts + posting + verify = 4 pre-writer questions, and one migration question makes 5.
    assert ("Ask the Token Saver question and the feedback drafts question and the feedback posting question "
            "and the verify question in one AskUserQuestion, then the migration questions listed above in a "
            "second call (at most 4 per call).") in block


def test_question_steps_split_by_the_limit_with_a_verify_question():
    steps = upgrade_preflight.question_steps
    rows = [VERIFY_ROW]
    assert upgrade_preflight.QUESTION_LIMIT == 4
    assert steps(False, [], "absent", "absent", rows)[0] == (
        "Ask one AskUserQuestion with the Token Saver question and the feedback drafts question and the "
        "feedback posting question and the verify question.")  # 4 pre-writer questions fit one call
    assert steps(True, [("backlog", {})] * 3, "set", "enabled", rows)[0] == (
        "Ask one AskUserQuestion with the verify question and every migration question listed above.")  # 1 + 3
    assert steps(True, [("backlog", {})] * 4, "set", "enabled", rows)[0].startswith(
        "Ask the verify question in one AskUserQuestion, then the migration questions")  # 1 + 4 = 5
    assert steps(True, [], "set", "enabled", rows)[0] == "Ask one AskUserQuestion with the verify question."
    assert steps(True, [], "set", "enabled", []) == []
    assert steps(True, [], "set", "enabled") == []


def test_verify_question_card_stays_read_only(tmp_path, capsys, tools_on_path):
    root = verify_project(tmp_path, name="vro")
    before = tree_and_home(root)
    assert "Verify question:" in run_card(capsys, root)
    assert tree_and_home(root) == before


def test_verify_candidates_break_the_noop_proof(tmp_path, capsys, monkeypatch, tools_on_path):
    root = ucp.make_up_to_date(tmp_path)
    monkeypatch.setattr(doctor_probes, "_gh_environment", lambda: dict(GH_OK))
    assert "Nothing to do" in run_card(capsys, root)  # control: nothing detected, so nothing to ask
    (root / "pyproject.toml").write_text(VERIFY_PYPROJECT, encoding="utf-8")
    card = run_card(capsys, root)
    assert "Nothing to do" not in card
    assert f"Verify question: {upgrade_preflight.VERIFY_QUESTION}" in next_block(card)


def test_unattended_line_names_only_the_high_confidence_candidates(tmp_path, capsys, monkeypatch):
    monkeypatch.setattr(detect_verify_commands.shutil, "which", lambda name: "/bin/pytest" if name == "pytest" else None)
    card = run_card(capsys, verify_project(tmp_path, token_saver=True))
    block = next_block(card)
    assert "- ruff check . (lint, low confidence, from pyproject.toml)" in block
    assert "Unattended: choose the high-confidence candidates only (pytest)." in block
    assert writer_line(card).endswith("--command pytest") and "ruff" not in writer_line(card)


def test_unattended_line_with_no_high_confidence_candidate_skips_the_step(tmp_path, capsys, monkeypatch):
    monkeypatch.setattr(detect_verify_commands.shutil, "which", lambda name: None)
    card = run_card(capsys, verify_project(tmp_path, token_saver=True))
    assert "Unattended: choose the high-confidence candidates only (none, so skip that step)." in next_block(card)
    assert writer_line(card).endswith("--command '<accepted command>'")


def test_detector_fault_keeps_the_card(tmp_path, capsys, monkeypatch, simulated):
    monkeypatch.setattr(detect_verify_commands, "detect", simulated.side_effect(OSError("unreadable")))
    card = run_card(capsys, verify_project(tmp_path, token_saver=True))
    assert upgrade_preflight.FALLBACK not in card and card.startswith(BEGIN)
    assert "verify candidates: 0" in card and "Verify question:" not in card


def test_writer_line_from_the_card_stores_the_commands(tmp_path, capsys, tools_on_path):
    root = verify_project(tmp_path, name="vwrite", token_saver=True)
    card = run_card(capsys, root)
    words = shlex.split(writer_line(card))
    assert words[:2] == ["python", "-B"] and words[2].endswith("scripts/set_verify_commands.py")
    assert set_verify_commands.main(words[3:]) == 0
    config = config_loader.load_config(config_path=ucp.config_path(root))
    assert config["build_commands"]["verify"] == ["pytest", "ruff check ."]
    assert "Verify question:" not in run_card(capsys, root)  # the list is set now, so the card stops asking


@pytest.mark.parametrize(
    ("config", "state"),
    [
        ({}, "absent"),
        ({"build_commands": {"default": "make"}}, "absent"),
        ({"build_commands": {"verify": []}}, "empty"),
        ({"build_commands": {"verify": None}}, "empty"),
        ({"build_commands": {"verify": [" "]}}, "empty"),
        ({"build_commands": {"verify": ["pytest"]}}, "set"),
        ({"build_commands": {"verify": "pytest"}}, "set"),
        ({"build_commands": "make"}, "absent"),
    ],
)
def test_verify_state(config, state):
    assert upgrade_preflight.verify_state(config) == state


def test_verify_writer_command_quotes_each_command():
    line = upgrade_preflight.verify_writer_command(Path("/p/plugin"), Path("/p/planwise/config.yaml"),
                                                   ["echo it's here", "a  b", "pytest"])
    words = shlex.split(line)
    assert words[2:] == ["/p/plugin/scripts/set_verify_commands.py", "--config", "/p/planwise/config.yaml",
                         "--command", "echo it's here", "--command", "a  b", "--command", "pytest"]
