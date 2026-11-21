"""`mech-council prune`: what a runs root keeps, what it drops, and what a run leaves behind."""

from __future__ import annotations

import json
import os
import subprocess
import sys
import time

import pytest

from .conftest import write_project_config

DAY_S = 86400.0


def _make_run(runs: str, name: str, *, mtime: float | None = None, size: int = 0, orchestrator_pid: int | None = None) -> str:
    """A run directory the way a run leaves it: a name like a run's, optionally filled."""
    path = os.path.join(runs, name)
    os.makedirs(path)
    if size:
        with open(os.path.join(path, "report.md"), "wb") as handle:
            handle.write(b"x" * size)
    if orchestrator_pid is not None:
        with open(os.path.join(path, "run.json"), "w", encoding="utf-8") as handle:
            json.dump({"pids": {"orchestrator": orchestrator_pid}}, handle)
    if mtime is not None:
        os.utime(path, (mtime, mtime))
    return path


def _dead_pid() -> int:
    process = subprocess.Popen(["true"])
    process.wait()
    return process.pid


def _runs_with(runs: str, count: int, *, spread_s: float = DAY_S) -> list[str]:
    """`count` run directories with distinct mtimes, oldest first by both name and mtime."""
    now = time.time()
    out = []
    for index in range(count):
        # the index rides in the name's day, so name order and mtime order agree
        out.append(os.path.basename(_make_run(runs, f"2026010{index}T000000-proj", mtime=now - (count - index) * spread_s, size=1024)))
    return out


def test_prune_help_and_flags(cli, ground):
    result = cli(["prune", "--help"], cwd=ground)
    assert result.returncode == 0
    assert "usage: mech-council prune" in result.stdout
    expectations = [
        (["prune", "--nope"], "unknown flag"),
        (["prune", "runs"], "accepts no positionals"),
        (["prune", "--dry-run=x"], "does not take a value"),
        (["prune", "--keep", "x"], "--keep wants a whole number"),
        (["prune", "--older-than", "y"], "--older-than wants a number of days"),
    ]
    for bad, message in expectations:
        failure = cli(bad, cwd=ground)
        assert failure.returncode == 2, (bad, failure.stderr)
        assert message in failure.stderr, (bad, failure.stderr)


def test_prune_of_a_missing_root_is_a_noop(cli, ground):
    result = cli(["prune"], cwd=ground, env={"COUNCIL_RUNS_DIR": os.path.join(ground, "nowhere")})
    assert result.returncode == 0
    assert "nothing to prune" in result.stdout


def test_a_council_named_prune_is_reserved(cli, project):
    write_project_config(
        project,
        """\
[councils.prune]
mode = "review"

[councils.prune.chair]
name = "Chair"

[[councils.prune.agents]]
name = "A"

[[councils.prune.agents]]
name = "B"
""",
    )
    # the config is refused wherever it is read …
    refused = cli(["list"], cwd=project)
    assert refused.returncode == 1
    assert "reserved" in refused.console
    # … and the name the council took is the subcommand's: it keeps pruning, it never convenes
    result = cli(["prune"], cwd=project, env={"COUNCIL_RUNS_DIR": os.path.join(os.path.dirname(project), "runs")})
    assert result.returncode == 0
    assert "nothing to prune" in result.stdout


def test_prune_keeps_the_newest_and_touches_nothing_else(cli, ground):
    runs = os.path.join(ground, "runs")
    os.makedirs(runs)
    names = _runs_with(runs, 4)
    # what is not a run's: a plain directory, and the sandbox slots of the kept runs, which survive
    plain = os.path.join(runs, "not-a-run")
    os.makedirs(os.path.join(plain, "data"))
    with open(os.path.join(plain, "data", "keep"), "w", encoding="utf-8") as handle:
        handle.write("here")
    # and a symlink named like a run, old enough to sit in the prunable range: neither it nor its target is touched
    target = os.path.join(ground, "outside")
    os.makedirs(target)
    with open(os.path.join(target, "precious"), "w", encoding="utf-8") as handle:
        handle.write("here")
    link = os.path.join(runs, "20260100T000000-link")
    os.symlink(target, link)
    old = time.time() - 30 * DAY_S
    os.utime(link, (old, old), follow_symlinks=False)
    for name in names:
        os.makedirs(os.path.join(runs, "sandbox", name, "seat1-a", "scratch"))

    result = cli(["prune", "--keep", "2"], cwd=ground, env={"COUNCIL_RUNS_DIR": runs})
    assert result.returncode == 0, result.console
    # the two oldest by mtime are gone, run directory and sandbox slot alike
    for name in names[:2]:
        assert not os.path.exists(os.path.join(runs, name)), name
        assert not os.path.exists(os.path.join(runs, "sandbox", name)), name
    for name in names[2:]:
        assert os.path.isdir(os.path.join(runs, name)), name
        assert os.path.isdir(os.path.join(runs, "sandbox", name)), name
    with open(os.path.join(plain, "data", "keep"), encoding="utf-8") as handle:
        assert handle.read() == "here"
    assert os.path.islink(link), "the symlink is still there"
    with open(os.path.join(target, "precious"), encoding="utf-8") as handle:
        assert handle.read() == "here"
    assert "pruned: 2 run(s), 2.0 KiB" in result.stdout
    assert "kept: 2" in result.stdout


def test_prune_dry_run_deletes_nothing(cli, ground):
    runs = os.path.join(ground, "runs")
    os.makedirs(runs)
    names = _runs_with(runs, 3)
    result = cli(["prune", "--keep", "1", "--dry-run"], cwd=ground, env={"COUNCIL_RUNS_DIR": runs})
    assert result.returncode == 0, result.console
    assert "would prune: 2 run(s), 2.0 KiB" in result.stdout
    for name in names:
        assert os.path.isdir(os.path.join(runs, name)), name


def test_prune_older_than_protects_the_recent(cli, ground):
    runs = os.path.join(ground, "runs")
    os.makedirs(runs)
    now = time.time()
    old = _make_run(runs, "20260101T000000-old", mtime=now - 30 * DAY_S, size=512)
    _make_run(runs, "20260102T000000-new", mtime=now - DAY_S, size=512)
    result = cli(["prune", "--keep", "0", "--older-than", "7"], cwd=ground, env={"COUNCIL_RUNS_DIR": runs})
    assert result.returncode == 0, result.console
    assert not os.path.exists(old)
    assert os.path.isdir(os.path.join(runs, "20260102T000000-new"))


def test_prune_skips_a_run_whose_orchestrator_is_alive(cli, ground):
    runs = os.path.join(ground, "runs")
    os.makedirs(runs)
    # the test process outlives the CLI's, so its pid reads as alive from the prune's side
    live = os.path.basename(_make_run(runs, "20260101T000000-live", orchestrator_pid=os.getpid()))
    _make_run(runs, "20260102T000000-dead", orchestrator_pid=_dead_pid())
    result = cli(["prune", "--keep", "0"], cwd=ground, env={"COUNCIL_RUNS_DIR": runs})
    assert result.returncode == 0, result.console
    assert os.path.isdir(os.path.join(runs, live)), "a live run is not deleted"
    assert "skipped:" in result.stdout
    assert not os.path.exists(os.path.join(runs, "20260102T000000-dead"))


def test_prune_zero_keep_empties_the_root_of_runs(cli, ground):
    runs = os.path.join(ground, "runs")
    os.makedirs(runs)
    names = _runs_with(runs, 3)
    os.makedirs(os.path.join(runs, "sandbox", names[0]))
    result = cli(["prune", "--keep", "0"], cwd=ground, env={"COUNCIL_RUNS_DIR": runs})
    assert result.returncode == 0, result.console
    for name in names:
        assert not os.path.exists(os.path.join(runs, name)), name
    # the sandbox root holds nothing the kept runs need: it goes too
    assert not os.path.exists(os.path.join(runs, "sandbox"))


def test_the_summary_counts_only_successful_removals(tmp_path, monkeypatch, capsys):
    """A run that cannot be removed is reported, stays out of the pruned count, and the command exits 1."""
    from mech_council import prune as prune_mod

    runs = str(tmp_path)
    for name in ("20260101T000000-stuck", "20260102T000000-free"):
        os.makedirs(os.path.join(runs, name))
    real_rmtree = prune_mod.shutil.rmtree

    def rmtree(path, *args, **kwargs):
        if path.endswith("20260101T000000-stuck"):
            raise OSError("device busy")
        real_rmtree(path, *args, **kwargs)

    monkeypatch.setattr(prune_mod.shutil, "rmtree", rmtree)
    assert prune_mod.main(["--runs-root", runs, "--keep", "0"]) == 1
    out = capsys.readouterr().out
    assert "could not remove 20260101T000000-stuck" in out
    assert "pruned: 1 run(s)" in out
    assert "kept: 1" in out
    assert os.path.isdir(os.path.join(runs, "20260101T000000-stuck"))


def test_prune_removes_orphaned_sandbox_slots(cli, ground):
    """A slot whose run directory is gone — a setup that died — goes; a live run's slot does not."""
    runs = os.path.join(ground, "runs")
    os.makedirs(runs)
    orphan = "20260100T000000-orphan"
    os.makedirs(os.path.join(runs, "sandbox", orphan, "scratch"))
    live = os.path.basename(_make_run(runs, "20260101T000000-live"))
    os.makedirs(os.path.join(runs, "sandbox", live, "scratch"))
    stray = os.path.join(runs, "sandbox", "not-a-slot")
    os.makedirs(stray)

    dry = cli(["prune", "--keep", "1", "--dry-run"], cwd=ground, env={"COUNCIL_RUNS_DIR": runs})
    assert dry.returncode == 0, dry.console
    assert "orphaned" in dry.stdout, dry.stdout
    assert os.path.isdir(os.path.join(runs, "sandbox", orphan)), "a dry run deletes nothing"

    real = cli(["prune", "--keep", "1"], cwd=ground, env={"COUNCIL_RUNS_DIR": runs})
    assert real.returncode == 0, real.console
    assert not os.path.exists(os.path.join(runs, "sandbox", orphan))
    assert os.path.isdir(os.path.join(runs, live)), "the kept run stays"
    assert os.path.isdir(os.path.join(runs, "sandbox", live)), "the kept run's slot stays"
    assert os.path.isdir(stray), "a slot that is not named like a run is not touched"


def test_rmtree_removes_a_ground_holding_a_symlink(tmp_path):
    """os.walk puts a link to a directory under dirs, where rmdir fails: the prune case's symlink
    is what left fixture grounds behind."""
    from tests.conftest import _rmtree

    ground = tmp_path / "ground"
    target = tmp_path / "outside"
    target.mkdir(parents=True)
    (ground / "runs").mkdir(parents=True)
    (ground / "runs" / "20260100T000000-link").symlink_to(target)
    _rmtree(str(ground))
    assert not ground.exists()
    assert target.exists(), "the link is removed, not its target"


@pytest.mark.skipif(sys.platform != "linux", reason="a sandboxed run needs unshare")
def test_a_sandboxed_run_leaves_no_sandbox_husk(cli, project, ground):
    """The run's tmpfs dies with it: what the runs root keeps of the sandbox is nothing."""
    runs = os.path.join(ground, "runs")
    os.makedirs(runs)
    result = cli(["review"], cwd=project, env={"COUNCIL_RUNS_DIR": runs}, timeout=150)
    assert result.returncode == 0, result.console
    assert result.run_dir, result.console
    leftover = os.path.join(os.path.dirname(result.run_dir), "sandbox", os.path.basename(result.run_dir))
    assert not os.path.exists(leftover), "the run's sandbox mount point should be gone"
    assert os.path.isdir(result.run_dir), "the run directory itself stays"
    assert sorted(os.listdir(runs)) == [os.path.basename(result.run_dir)], "the run is the root's only entry"


def test_an_in_place_run_leaves_no_sandbox_husk(cli, project, ground):
    """In place there is no tmpfs to unmount, but the run's scratch slots are its husk: they go too."""
    runs = os.path.join(ground, "runs")
    os.makedirs(runs)
    result = cli(["review", "--in-place"], cwd=project, env={"COUNCIL_RUNS_DIR": runs}, timeout=150)
    assert result.returncode == 0, result.console
    assert result.run_dir, result.console
    assert not os.path.exists(os.path.join(os.path.dirname(result.run_dir), "sandbox")), "the run's scratch slots should be gone"
    assert sorted(os.listdir(runs)) == [os.path.basename(result.run_dir)], "the run is the root's only entry"
