"""`mech-council doctor`: what a run needs here, checked without convening a council."""

from __future__ import annotations

import json
import os
import subprocess
import sys

from .conftest import FAKE_PI, write_project_config

#: a convenable fix council over the review crew
FIX_CONFIG = f"""\
[defaults]
pi_cli = "{FAKE_PI}"

[councils.review]
mode = "review"
goal = "Is this right?"

[councils.review.chair]
name = "Chair"

[[councils.review.agents]]
name = "Metic"

[[councils.review.agents]]
name = "Senior"

[councils.fixit]
mode = "fix"
review = "review"

[councils.fixit.chair]
name = "Chair"

[[councils.fixit.agents]]
name = "Forge"
"""

#: a convenable implement council naming a planner, and no fix council
IMPLEMENT_CONFIG = f"""\
[defaults]
pi_cli = "{FAKE_PI}"

[councils.planners]
mode = "plan"
goal = "Plan the build"

[councils.planners.chair]
name = "Chair"

[[councils.planners.agents]]
name = "P1"

[[councils.planners.agents]]
name = "P2"

[councils.build]
mode = "implement"
goal = "Build it"
planner = "planners"

[councils.build.chair]
name = "Chair"

[[councils.build.agents]]
name = "Forge"
"""


def _init_repo(path: str) -> None:
    """A clean baseline in the project's own repo."""
    subprocess.run(["git", "init", "-q"], cwd=path, check=True, capture_output=True)
    subprocess.run(["git", "add", "-A"], cwd=path, check=True, capture_output=True)
    subprocess.run(
        ["git", "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-qm", "base"],
        cwd=path,
        check=True,
        capture_output=True,
    )


def test_doctor_passes_on_a_working_host(cli, project):
    result = cli(["doctor"], cwd=project)
    assert result.returncode == 0, result.console
    out = result.stdout
    assert "ok:   pi fake-pi 0.0" in out
    assert "ok:   config: " in out
    assert "2 convenable council(s): review, plan" in out
    if sys.platform == "linux":
        assert "ok:   namespaces: unshare(CLONE_NEWUSER|CLONE_NEWNS) works" in out
    assert "ok:   run import: " in out
    assert "ok:   runs root: " in out
    assert "everything a run needs is in place" in out


def test_doctor_fails_when_pi_is_missing(cli, project, ground):
    write_project_config(
        project,
        """\
[councils.review]
mode = "review"

[councils.review.chair]
name = "Chair"

[[councils.review.agents]]
name = "A"

[[councils.review.agents]]
name = "B"
""",
    )
    empty = os.path.join(ground, "empty-bin")
    os.makedirs(empty, exist_ok=True)
    result = cli(["doctor"], cwd=project, env={"PATH": empty})
    assert result.returncode == 1
    assert "fail: pi: no pi CLI found" in result.stdout
    assert "a run would refuse here" in result.stdout


def test_doctor_fails_when_a_report_renderer_is_missing(cli, project, tmp_path):
    (tmp_path / "sitecustomize.py").write_text(
        """\
import importlib.abc, sys

class _Missing(importlib.abc.MetaPathFinder):
    def find_spec(self, fullname, path=None, target=None):
        if fullname == 'mech_council.render.report_fix':
            raise ImportError("cannot import name 'report_fix' from 'mech_council.render'")
        return None

sys.meta_path.insert(0, _Missing())
""",
        encoding="utf-8",
    )
    base = os.environ.get("PYTHONPATH", "")
    prefix = f"{base}{os.pathsep}" if base else ""
    result = cli(["doctor"], cwd=project, env={"PYTHONPATH": prefix + str(tmp_path)})
    assert result.returncode == 1, result.console
    assert "fail: run import: ImportError: cannot import name 'report_fix'" in result.stdout
    assert "a run would refuse here" in result.stdout


def test_doctor_fails_on_broken_config(cli, project):
    write_project_config(project, "[defaults\nnot toml")
    result = cli(["doctor"], cwd=project)
    assert result.returncode == 1
    assert "fail: config:" in result.stdout
    assert "not valid TOML" in result.stdout


def test_doctor_fails_when_every_council_is_a_template(cli, project):
    write_project_config(
        project,
        """\
[councils._base]
mode = "review"

[councils._base.chair]
name = "Chair"

[[councils._base.agents]]
name = "A"

[[councils._base.agents]]
name = "B"
""",
    )
    result = cli(["doctor"], cwd=project)
    assert result.returncode == 1, result.console
    assert "fail: config:" in result.stdout
    assert "no council convenes" in result.stdout
    assert "a run would refuse here" in result.stdout


def test_doctor_fails_when_the_only_council_does_not_convene(cli, project):
    write_project_config(
        project,
        """\
[councils.solo]
mode = "review"

[councils.solo.chair]
name = "Chair"

[[councils.solo.agents]]
name = "Only"
""",
    )
    result = cli(["doctor"], cwd=project)
    assert result.returncode == 1, result.console
    assert "fail: config:" in result.stdout
    assert "no council convenes" in result.stdout
    assert "a council needs" in result.stdout
    assert "a run would refuse here" in result.stdout


def test_doctor_notes_a_council_that_does_not_convene(cli, project):
    write_project_config(
        project,
        f"""\
[defaults]
pi_cli = "{FAKE_PI}"

[councils.review]
mode = "review"
goal = "Is this right?"

[councils.review.chair]
name = "Chair"

[[councils.review.agents]]
name = "Metic"

[[councils.review.agents]]
name = "Senior"

[councils.solo]
mode = "review"

[councils.solo.chair]
name = "Chair"

[[councils.solo.agents]]
name = "Only"

[councils._base]
mode = "review"

[councils._base.chair]
name = "Chair"

[[councils._base.agents]]
name = "A"

[[councils._base.agents]]
name = "B"
""",
    )
    result = cli(["doctor"], cwd=project)
    assert result.returncode == 0, result.console
    assert "1 convenable council(s): review + 1 template(s)" in result.stdout
    assert "note: [councils.solo] convenes 1 agent(s)" in result.stdout
    assert "a run would refuse here" not in result.stdout


def test_doctor_fails_when_git_is_missing_and_a_fix_council_is_offered(cli, project, ground):
    """A fix run commits each verified finding, so without git it would refuse: doctor says so."""
    write_project_config(project, FIX_CONFIG)
    empty = os.path.join(ground, "empty-bin")
    os.makedirs(empty, exist_ok=True)
    result = cli(["doctor"], cwd=project, env={"PATH": empty})
    assert result.returncode == 1, result.console
    assert "fail: git: not reachable" in result.stdout
    assert "a fix run would refuse here" in result.stdout


def test_doctor_fails_when_the_project_is_not_a_git_repo_and_a_fix_council_is_offered(cli, tmp_path):
    bare = os.path.join(str(tmp_path), "proj")
    os.makedirs(bare)
    write_project_config(bare, FIX_CONFIG)
    result = cli(["doctor"], cwd=bare)
    assert result.returncode == 1, result.console
    assert "fail: git:" in result.stdout
    assert "not a git repo" in result.stdout


def test_doctor_fails_when_the_project_is_not_a_git_repo_even_if_the_fix_council_does_not_commit(cli, tmp_path):
    """commit = false still needs the repo: a blocked finding rolls back to its pre-tree, which is a git fact."""
    bare = os.path.join(str(tmp_path), "proj")
    os.makedirs(bare)
    write_project_config(bare, FIX_CONFIG.replace('mode = "fix"', 'mode = "fix"\ncommit = false'))
    result = cli(["doctor"], cwd=bare)
    assert result.returncode == 1, result.console
    assert "fail: git:" in result.stdout
    assert "not a git repo" in result.stdout


def test_doctor_notes_git_for_an_implement_council_without_failing(cli, project, ground):
    """An implement run without git proceeds with a weaker diff: a note, not a fail."""
    write_project_config(project, IMPLEMENT_CONFIG)
    empty = os.path.join(ground, "empty-bin")
    os.makedirs(empty, exist_ok=True)
    result = cli(["doctor"], cwd=project, env={"PATH": empty})
    assert result.returncode == 0, result.console
    assert "note: git: not reachable" in result.stdout
    assert "fail: git" not in result.stdout


def test_doctor_reports_the_branch_of_a_git_project(cli, project):
    write_project_config(project, FIX_CONFIG)
    _init_repo(project)
    result = cli(["doctor"], cwd=project)
    assert result.returncode == 0, result.console
    assert "ok:   git: on branch" in result.stdout
    doc = json.loads(cli(["doctor", "--json"], cwd=project).stdout)
    git = _first(doc, "git")
    assert git["status"] == "ok"
    assert git["repo"] is True
    assert git["dirty"] is False


def test_doctor_notes_a_dirty_tree_when_a_build_council_is_offered(cli, project):
    write_project_config(project, FIX_CONFIG)
    _init_repo(project)
    with open(os.path.join(project, "dirty.txt"), "w", encoding="utf-8") as handle:
        handle.write("x\n")
    result = cli(["doctor"], cwd=project)
    assert result.returncode == 0, result.console
    assert "ok:   git: on branch" in result.stdout
    assert "note: git: the tree is dirty" in result.stdout


def test_doctor_notes_a_missing_config_without_failing(cli, ground, child_env):
    bare = os.path.join(ground, "bare")
    os.makedirs(bare, exist_ok=True)
    bindir = os.path.join(ground, "bin")
    os.makedirs(bindir, exist_ok=True)
    os.symlink(FAKE_PI, os.path.join(bindir, "pi"))
    result = cli(["doctor"], cwd=bare, env={"PATH": bindir + os.pathsep + child_env["PATH"]})
    assert result.returncode == 0, result.console
    assert "note: config: no council.toml" in result.stdout
    assert "ok:   pi fake-pi 0.0" in result.stdout


def test_doctor_fails_when_the_runs_root_is_inside_the_project(cli, project):
    result = cli(["doctor"], cwd=project, env={"COUNCIL_RUNS_DIR": os.path.join(project, "runs")})
    assert result.returncode == 1
    assert "fail: runs root:" in result.stdout
    assert "inside the project" in result.stdout


def test_doctor_notes_a_nested_council(cli, project):
    result = cli(["doctor"], cwd=project, env={"COUNCIL_RUN_DIR": "a-run"}, scrub=False)
    assert result.returncode == 0, result.console
    assert "refusing to start a nested council" in result.stdout


def _first(doc: dict, name: str) -> dict:
    """The primary check of a name: the first one, a check's notes follow it."""
    return next(check for check in doc["checks"] if check["check"] == name)


def test_doctor_json_reports_the_checks(cli, project):
    result = cli(["doctor", "--json"], cwd=project)
    assert result.returncode == 0, result.console
    doc = json.loads(result.stdout)
    assert doc["ok"] is True
    assert _first(doc, "fork")["status"] == "ok"
    config = _first(doc, "config")
    assert config["status"] == "ok"
    assert config["councils"] == ["review", "plan"]
    assert os.path.join(project, "council.toml") in config["where"]
    pi = _first(doc, "pi")
    assert pi["status"] == "ok"
    assert pi["version"] == "fake-pi 0.0"
    assert pi["pi_cli"] == FAKE_PI
    assert pi["stated"] is True
    assert _first(doc, "run_import")["status"] == "ok"
    # no build council convenes, so the run needs no git and no git check is owed
    assert "git" not in [check["check"] for check in doc["checks"]]
    if sys.platform == "linux":
        assert _first(doc, "namespaces")["status"] == "ok"
    assert _first(doc, "runs_root")["status"] == "ok"
    assert all(check["status"] in ("ok", "note", "fail") for check in doc["checks"])


def test_doctor_json_reports_the_failing_check(cli, project, ground):
    write_project_config(
        project,
        """\
[councils.review]
mode = "review"

[councils.review.chair]
name = "Chair"

[[councils.review.agents]]
name = "A"

[[councils.review.agents]]
name = "B"
""",
    )
    empty = os.path.join(ground, "empty-bin")
    os.makedirs(empty, exist_ok=True)
    result = cli(["doctor", "--json"], cwd=project, env={"PATH": empty})
    assert result.returncode == 1
    doc = json.loads(result.stdout)
    assert doc["ok"] is False
    failed = [check["check"] for check in doc["checks"] if check["status"] == "fail"]
    assert failed == ["pi"]


def test_doctor_json_flag_forms(cli, project):
    assert cli(["doctor", "--json"], cwd=project).returncode == 0
    result = cli(["doctor", "--json", "3"], cwd=project)
    assert result.returncode == 2
    assert "accepts no positionals" in result.stderr
    result = cli(["doctor", "--json=true"], cwd=project)
    assert result.returncode == 2
    assert "does not take a value" in result.stderr


def test_doctor_help_and_unknown_flag(cli, ground):
    assert cli(["doctor", "--help"], cwd=ground).returncode == 0
    result = cli(["doctor", "--nope"], cwd=ground)
    assert result.returncode == 2
    assert "unknown flag" in result.stderr
