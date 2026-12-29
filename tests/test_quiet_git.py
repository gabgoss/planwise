"""No git command of a test may leave a background maintenance process behind. See `quiet_git.py`."""

import os
import subprocess

import quiet_git


def commit_trace(repo, env):
    """Commit once in a new repository, and return git's trace of the processes it started."""
    repo.mkdir()
    subprocess.run(["git", "init", "-q", str(repo)], env=env, check=True, capture_output=True, timeout=60)
    done = subprocess.run(
        ["git", "-C", str(repo), "-c", "user.name=t", "-c", "user.email=t@example.com",
         "commit", "-q", "--allow-empty", "-m", "one"],
        env={**env, "GIT_TRACE": "1"}, check=True, capture_output=True, text=True, timeout=60)
    assert "git commit" in done.stderr, "the trace shows no commit, so it can prove nothing"
    return done.stderr


def test_a_commit_in_a_test_starts_no_background_maintenance(tmp_path):
    assert "maintenance run" not in commit_trace(tmp_path / "quiet", dict(os.environ))


def test_the_trace_shows_maintenance_when_the_setting_is_absent(tmp_path):
    env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_CONFIG_")}
    # In the foreground, so this control leaves no process behind either.
    env.update(GIT_CONFIG_COUNT="1", GIT_CONFIG_KEY_0="maintenance.autoDetach", GIT_CONFIG_VALUE_0="false")
    assert "maintenance run" in commit_trace(tmp_path / "loud", env)


def test_the_setting_follows_the_callers_own_pairs_and_is_added_once():
    env = {"GIT_CONFIG_COUNT": "1", "GIT_CONFIG_KEY_0": "core.autocrlf", "GIT_CONFIG_VALUE_0": "false"}
    quiet_git.stop_background_maintenance(env)
    expected = {
        "GIT_CONFIG_COUNT": "2",
        "GIT_CONFIG_KEY_0": "core.autocrlf", "GIT_CONFIG_VALUE_0": "false",
        "GIT_CONFIG_KEY_1": "maintenance.auto", "GIT_CONFIG_VALUE_1": "false",
    }
    assert env == expected
    quiet_git.stop_background_maintenance(env)
    assert env == expected


def test_an_empty_count_reads_as_no_pairs():
    env = {"GIT_CONFIG_COUNT": ""}
    quiet_git.stop_background_maintenance(env)
    assert env == {"GIT_CONFIG_COUNT": "1", "GIT_CONFIG_KEY_0": "maintenance.auto", "GIT_CONFIG_VALUE_0": "false"}
