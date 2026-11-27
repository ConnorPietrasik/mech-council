"""Startup and an unusable member, through the real CLI."""

from __future__ import annotations

import json
import os
import sys

import pytest

from mech_council import startup
from mech_council.cli import ConfigError
from mech_council.run import RESULTS
from mech_council.sandbox import mount

from .conftest import DEFAULT_CONFIG, FAKE_PI, no_user_config, write_project_config

pytestmark = [pytest.mark.timeout(180)]


def runs_env(project: str) -> dict:
    return {"COUNCIL_RUNS_DIR": os.path.join(os.path.dirname(project), "runs")}


# ------------------------------------------------------------ Who asked to run in place


def launched(argv: list[str], project: str, environ: dict[str, str] | None = None):
    """`startup.convene` with no user config in reach, and the `Launch` it built."""
    env = runs_env(project)
    env["XDG_CONFIG_HOME"] = os.path.join(os.path.dirname(project), "no-user-config")  # a directory nothing creates
    env.update(environ or {})
    _args, launch = startup.convene([*argv, "-p", project], environ=env)
    return launch


def convened(argv: list[str], project: str, environ: dict[str, str] | None = None):
    """`startup.convene` with no user config in reach: the notes are what it hands the CLI to print."""
    launch = launched(argv, project, environ)
    return launch.notes, launch.council


def state_the_knobs(project: str, *lines: str) -> str:
    path = os.path.join(project, "council.toml")
    with open(path, encoding="utf-8") as handle:
        text = handle.read()
    with open(path, "w", encoding="utf-8") as handle:
        handle.write(text.replace("[defaults]\n", "[defaults]\n" + "".join(f"{line}\n" for line in lines), 1))
    return path


def test_the_sandbox_is_still_the_default_on_a_host_that_has_namespaces(project):
    notes, council = convened(["review"], project)
    assert council.in_place is False
    assert not any("in place" in note for note in notes), notes


def test_the_flag_says_what_in_place_costs(project):
    notes, council = convened(["review", "--in-place"], project)
    assert council.in_place is True
    said = next(note for note in notes if "--in-place" in note)
    assert "share one project" in said and "journaled" in said, said


def test_a_council_asking_for_in_place_names_the_file_that_asked(project):
    config = state_the_knobs(project, "in_place = true", "sandbox_mib = 64")
    notes, council = convened(["review"], project)
    assert council.in_place is True
    said = next(note for note in notes if "asked for by" in note)
    assert config in said, f"the note must name who asked: {said}"
    assert "sandbox_mib = 64 is ignored" in said, "a knob in place cannot honor is said so"


def test_a_build_run_names_the_mode_as_the_reason_for_in_place(project):
    write_project_config(
        project,
        """\
[defaults]
pi_cli = "{pi_cli}"
max_rounds = 1

[councils.build]
goal = "Build it"
mode = "implement"
planner = "plan"

[councils.build.chair]
name = "Chair"

[[councils.build.agents]]
name = "Forge"

[councils.plan]
goal = "How should we do it?"
mode = "plan"

[councils.plan.chair]
name = "Chair"

[[councils.plan.agents]]
name = "Planner"

[[councils.plan.agents]]
name = "Checker"
""".format(pi_cli=FAKE_PI),
    )
    notes, council = convened(["build"], project)
    assert council.in_place is True
    said = next(note for note in notes if "in place" in note)
    assert "implement" in said, f"the note must name the mode: {said}"
    assert "no namespaces" not in said, f"the mode is the reason, not the host: {said}"


def test_a_build_run_that_declines_in_place_blames_the_mode_not_the_file(project):
    """`in_place = false` is a stated line, but it asked for the opposite: the mode is the reason."""
    write_project_config(
        project,
        """\
[defaults]
pi_cli = "{pi_cli}"
max_rounds = 1

[councils.build]
goal = "Build it"
mode = "implement"
planner = "plan"
in_place = false

[councils.build.chair]
name = "Chair"

[[councils.build.agents]]
name = "Forge"

[councils.plan]
goal = "How should we do it?"
mode = "plan"

[councils.plan.chair]
name = "Chair"

[[councils.plan.agents]]
name = "Planner"

[[councils.plan.agents]]
name = "Checker"
""".format(pi_cli=FAKE_PI),
    )
    notes, council = convened(["build"], project)
    assert council.in_place is True, "an implement run works in place even when the config declines"
    said = next(note for note in notes if "in place" in note)
    assert "implement" in said, f"the note must name the mode: {said}"
    assert "asked for by" not in said, f"a false line did not ask for this: {said}"


def test_a_host_with_no_namespaces_runs_in_place_instead_of_refusing(project, monkeypatch):
    monkeypatch.setattr(mount, "supported", lambda: False)
    notes, council = convened(["review"], project)
    assert council.in_place is True, "no namespaces is a reason to run in place, not to refuse"
    assert any("no namespaces" in note and "running in place" in note for note in notes), notes


def errored(**extra) -> str:
    """A first prompt that settles the way pi settles a provider failure."""
    return json.dumps([dict({"contains": "", "stop_reason": "error", "error_message": "429 provider quota exhausted"}, **extra)])


# ------------------------------------------------------------ The non-interactive fallback


def test_no_terminal_on_stdin_takes_the_none_posture_unless_one_is_stated(project, monkeypatch):
    monkeypatch.setattr(startup, "stdin_is_terminal", lambda: False)
    notes, council = convened(["review"], project)
    assert council.human == "none"
    assert any("not a terminal" in note and "none" in note for note in notes), notes

    assert convened(["review", "--human", "blocking"], project)[1].human == "blocking", "the flag states a posture"
    state_the_knobs(project, 'human = "non_blocking"')
    assert convened(["review"], project)[1].human == "non_blocking", "so does the config"


def test_a_terminal_on_stdin_keeps_the_default_posture(project, monkeypatch):
    monkeypatch.setattr(startup, "stdin_is_terminal", lambda: True)
    notes, council = convened(["review"], project)
    assert council.human == "blocking"
    assert not any("terminal" in note for note in notes), notes


# ------------------------------------------------------------ The config loader shape 1


def test_an_unusable_seat_leaves_only_the_minimal_report_and_a_finalized_manifest(cli, project):
    """An `errored()` run: exits one naming the member, the ladder's four prompts spent per seat, no
    repair and no round, and three files plus a finalized manifest.
    """
    result = cli(["review"], cwd=project, env=dict(runs_env(project), FAKE_PI_SCRIPT=errored()), timeout=150)
    assert result.returncode == 1
    console = result.console.lower()
    for named in ("agent1", "unusable", "429 provider quota exhausted"):
        assert named in console, f"the line names the member and pi's message: {console}"
    records = result.manifest["members"]
    seats = [record for record in records.values() if record["kind"] == "seat"]
    assert len(seats) == 2
    assert all(record["prompts"] == 4 for record in seats), f"the ladder spends its four prompts: {[r['prompts'] for r in seats]}"
    restarts = [row for row in result.events if row["event"] == "member_restart"]
    assert len(restarts) == 2, "the ladder recreates each dead seat before it gives up"
    chair = [record for record in records.values() if record["kind"] == "chair"][0]
    assert chair["prompts"] <= 1, "the chair is never asked to repair a dead council"
    assert result.manifest["outcome"] == "aborted"
    kinds = [row["event"] for row in result.events]
    assert "round_summary" not in kinds, "nobody deliberates after a seat is found unusable"
    assert "verdict_rejected" not in kinds, "a dead council is not asked to repair itself"
    written = sorted(name for name in os.listdir(result.run_dir) if os.path.isfile(os.path.join(result.run_dir, name)))
    assert written == ["events.jsonl", "report.md", "run.json"], written
    assert result.manifest["finished"], "run.json is finalized, not left as created"
    report = result.report()
    assert "aborted" in report.lower() and "429" in report, "the minimal report says why"
    assert "consensus findings" not in report.lower()


def test_a_run_never_told_its_verbosity_writes_only_the_report(cli, project):
    """The built-in verbosity is `quiet`: the report is the run's only artifact."""
    write_project_config(project, DEFAULT_CONFIG.format(pi_cli=FAKE_PI).replace('verbosity = "debug"\n', ""))
    result = cli(["review"], cwd=project, env=dict(runs_env(project), FAKE_PI_SCRIPT=errored()), timeout=150)
    assert result.returncode == 1
    written = sorted(name for name in os.listdir(result.run_dir) if os.path.isfile(os.path.join(result.run_dir, name)))
    assert written == ["report.md"], written
    assert result.events == [] and result.manifest == {}
    assert "disk: nothing beyond the report" in result.console


def test_verbosity_debug_keeps_the_manifest_and_the_event_log(cli, project):
    write_project_config(project, DEFAULT_CONFIG.format(pi_cli=FAKE_PI).replace('verbosity = "debug"\n', ""))
    result = cli(["review", "--verbosity", "debug"], cwd=project, env=dict(runs_env(project), FAKE_PI_SCRIPT=errored()), timeout=150)
    assert result.returncode == 1
    written = sorted(name for name in os.listdir(result.run_dir) if os.path.isfile(os.path.join(result.run_dir, name)))
    assert written == ["events.jsonl", "report.md", "run.json"], written
    assert result.manifest["settings"]["verbosity"] == "debug"


# ------------------------------------------------------------ The config loader shape 2


def test_a_member_whose_launcher_never_reaches_pi_exits_one_with_minimal_artifacts(cli, project):
    """A launcher that answers `--version` and dies on the RPC form: exit 1, and the run dir still holds the report and `run.json`."""
    broken = os.path.join(os.path.dirname(project), "half-a-pi")
    with open(broken, "w", encoding="utf-8") as handle:
        handle.write('#!/bin/sh\nif [ "$1" = "--version" ]; then echo 9.9.9; exit 0; fi\nexit 1\n')
    os.chmod(broken, 0o755)
    config = os.path.join(project, "council.toml")
    with open(config, encoding="utf-8") as handle:
        text = handle.read()
    with open(config, "w", encoding="utf-8") as handle:
        handle.write(text.replace(f'pi_cli = "{FAKE_PI}"', f'pi_cli = "{broken}"'))
    result = cli(["review"], cwd=project, env=runs_env(project), timeout=150)
    assert result.returncode == 1, result.console
    if result.run_dir:  # the run dir exists once setup ran
        written = sorted(name for name in os.listdir(result.run_dir) if os.path.isfile(os.path.join(result.run_dir, name)))
        assert "run.json" in written and "report.md" in written, written
        assert result.manifest["outcome"] == "aborted"


def test_an_unresolvable_pi_cli_leaves_no_run_directory(cli, project):
    write_project_config(project, text=None)
    config = os.path.join(project, "council.toml")
    with open(config, encoding="utf-8") as handle:
        text = handle.read()
    with open(config, "w", encoding="utf-8") as handle:
        handle.write(text.replace(f'pi_cli = "{FAKE_PI}"', 'pi_cli = "no-such-pi-binary"'))
    result = cli(["review"], cwd=project, env=runs_env(project))
    assert result.returncode == 1
    assert "pi" in result.console.lower()
    assert result.run_dir is None


# ------------------------------------------------------------ extends, through the CLI


def test_a_council_that_extends_another_convenes_the_inherited_roster(cli, project):
    """`review-staged` states a goal and nothing else: the seats, the chair and the knobs come from `review`."""
    config = os.path.join(project, "council.toml")
    with open(config, encoding="utf-8") as handle:
        text = handle.read()
    with open(config, "w", encoding="utf-8") as handle:
        handle.write(text + '[councils.review-staged]\nextends = "review"\ngoal = "Did whoever staged this do a good job?"\n')
    result = cli(["review-staged"], cwd=project, env=dict(runs_env(project), FAKE_PI_SCRIPT=errored()), timeout=150)
    assert result.returncode == 1, result.console
    assert "extends review" in result.console, "the console says whose roster is convening"
    assert result.manifest["extends"] == ["review"], "and the manifest carries the chain"
    assert [row["name"] for row in result.manifest["roster"]] == ["Metic", "Senior"], "the roster is the parent's"
    assert result.manifest["goal"] == "Did whoever staged this do a good job?", "the goal is the child's"
    assert "extends review" in result.report(), "the report names the lineage it ran under"


def test_a_template_is_not_a_council_you_name(cli, project):
    config = os.path.join(project, "council.toml")
    with open(config, encoding="utf-8") as handle:
        text = handle.read()
    with open(config, "w", encoding="utf-8") as handle:
        handle.write(text + '[councils._bench]\n\n[[councils._bench.agents]]\nname = "Metic"\n')
    result = cli(["_bench"], cwd=project, env=runs_env(project))
    assert result.returncode == 2, result.console
    assert "template" in result.console and "_bench" in result.console
    assert result.run_dir is None, "a refused selection creates nothing"


def test_a_file_of_nothing_but_templates_names_no_council_to_convene(cli, project):
    """Selection offers only convenable councils: a file of templates is refused outright, with no offer list."""
    write_project_config(project, '[councils._bench]\n\n[[councils._bench.agents]]\nname = "Metic"\n')
    result = cli([], cwd=project, env=runs_env(project))
    assert result.returncode == 2, result.console
    assert "states no council to convene" in result.console and "template" in result.console, result.console
    assert result.run_dir is None, "a refused selection creates nothing"


# ------------------------------------------------------------ The config loader shape 3


def test_an_unknown_model_warns_on_stderr_and_the_run_goes_anyway(cli, project):
    """`Model "X" not found for provider "Y"` is a warning, never a refusal."""
    warning = 'Model "vision-pro" not found for provider "pi"; using the default'
    result = cli(["review"], cwd=project, env=dict(runs_env(project), FAKE_PI_STARTLE=warning), timeout=150)
    assert result.returncode == 0, result.console
    assert warning in result.console, "the warning reaches the operator, once per member"
    assert result.manifest["outcome"] in RESULTS, "the run still ends with a word that means a result was written"
    warned = [base for base, record in result.manifest["members"].items() if record.get("model_warning")]
    assert warned, "the report records the warning per seat"


# -------------------------------------------------------------------- The chair


def test_a_chair_that_errors_its_first_publication_climbs_the_ladder_and_exits_one(cli, project):
    """The chair's eager spawn: the chair's unusable shape is presented on its *publication* pass, after
    the ladder spends its two continues and its recreate on the same dead provider."""
    script = json.dumps(
        [
            {"contains": "Phase 0", "reply": {"findings": [{"claim": "a real finding", "severity": "major", "evidence": "src/app.py:1"}]}},
            {"contains": "# Deduplicate", "stop_reason": "error", "error_message": "500 upstream unavailable"},
            {"contains": "500 upstream unavailable", "stop_reason": "error", "error_message": "500 upstream unavailable"},
        ]
    )
    result = cli(["review"], cwd=project, env=dict(runs_env(project), FAKE_PI_SCRIPT=script), timeout=150)
    assert result.returncode == 1, result.console
    assert "chair" in result.console.lower() and "500 upstream unavailable" in result.console
    chair = [r for r in result.manifest["members"].values() if r["kind"] == "chair"][0]
    assert chair["prompts"] == 4, f"the ladder spends the chair's four prompts: {chair['prompts']}"


# ---------------------------------------------------------- Consenting to `--output`


def test_a_consent_question_with_no_stdin_at_all_refuses_rather_than_crashes(project, tmp_path, monkeypatch):
    """fd 0 closed before the run started (`0<&-`) leaves `sys.stdin` None."""
    target = tmp_path / "report.md"
    target.write_text("handwritten\n")
    launch = launched(["review", "-o", str(target)], project)
    monkeypatch.setattr(sys, "stdin", None)
    with pytest.raises(ConfigError, match="was left alone"):
        startup.confirm_overwrite(launch)
    assert target.read_text() == "handwritten\n", "no answer replaces nothing"


# --------------------------------------------------- the env the suite hands a convene


def test_an_inherited_run_marker_never_reaches_a_convene_built_by_the_harness(project, monkeypatch):
    """Every seat's own env carries the run markers, and an inherited one makes a convene refuse to start."""
    monkeypatch.setenv("COUNCIL_RUN_DIR", "20261101T000000-parent")
    monkeypatch.setenv("COUNCIL_RUN_PATH", "/nowhere/this-suite-never-made-this-run")
    env = no_user_config(**runs_env(project))
    assert not {"COUNCIL_RUN_DIR", "COUNCIL_RUN_PATH"} & env.keys(), "the scrub is what keeps the guard asleep"
    launched(["review"], project, env)


# ------------------------------------------------- the same-second collision


def test_a_same_second_collision_renames_the_sandbox_with_the_run(project):
    """The pid suffix is not only for the run directory: the sandbox path follows the rename."""
    launch = launched(["review"], project)
    original = launch.run_dir
    os.makedirs(launch.run_dir)  # the first run of this second already claimed the name
    run_dir = startup.create_run_dir(launch)
    assert run_dir != original
    assert launch.run_name.endswith(f"-{os.getpid()}")
    assert launch.sandbox_dir == os.path.join(launch.runs_dir, "sandbox", launch.run_name), launch.sandbox_dir


def test_the_sandbox_setup_sees_the_renamed_run(project, monkeypatch):
    """The run directory is claimed before the sandbox is established, so the collision's rename
    reaches the setup and the scratch paths are made at the run's own name."""
    from mech_council import cli as cli_mod
    from mech_council.sandbox import setup as sandbox_setup

    launch = launched(["review"], project)
    os.makedirs(launch.run_dir)  # force the collision's rename

    seen: dict[str, str] = {}

    class Seat:
        def close(self):
            return None

    def establish(*, sandbox_dir, **kwargs):
        seen["sandbox_dir"] = sandbox_dir
        return Seat()

    async def orchestrate(launch, sandbox):
        return 0

    monkeypatch.setattr(sandbox_setup, "establish", establish)
    monkeypatch.setattr("mech_council.run.orchestrate", orchestrate)
    assert cli_mod._run_council(launch) == 0
    assert seen["sandbox_dir"] == launch.sandbox_dir, "the setup was handed the renamed path"
    assert launch.sandbox_dir.endswith(f"-{os.getpid()}")


def test_a_signal_during_setup_leaves_no_empty_run_directory(project, monkeypatch):
    """A Ctrl-C while the sandbox is established clears the still-empty run directory, and the signal passes through."""
    from mech_council import cli as cli_mod
    from mech_council.sandbox import setup as sandbox_setup

    launch = launched(["review"], project)

    def establish(**kwargs):
        raise KeyboardInterrupt

    monkeypatch.setattr(sandbox_setup, "establish", establish)
    with pytest.raises(KeyboardInterrupt):
        cli_mod._run_council(launch)
    assert not os.path.isdir(launch.run_dir), "the signal must not leave an empty run directory"


def test_a_leftover_renamed_name_is_a_clean_error(project):
    """A crashed run left the pid-suffixed name behind: the second claim fails as a ConfigError, not a raw OSError."""
    launch = launched(["review"], project)
    os.makedirs(launch.run_dir)  # claim the name
    os.makedirs(os.path.join(launch.runs_dir, f"{launch.run_name}-{os.getpid()}"))  # the crashed run's leftover
    with pytest.raises(ConfigError):
        startup.create_run_dir(launch)
