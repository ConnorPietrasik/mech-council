"""The only family that spends tokens."""

from __future__ import annotations

import json
import os
import signal
import subprocess
import sys

import pytest

from mech_council.run import RESULTS

from .conftest import no_user_config

TOY = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "testdata", "toy-project")

#: only the token-spending case carries `slow`; every other check in this file is free.


def _run(argv: list[str], cwd: str, env: dict, timeout: int) -> subprocess.CompletedProcess:
    process = subprocess.Popen(
        [sys.executable, "-m", "mech_council", *argv],
        cwd=cwd,
        env=env,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        start_new_session=True,
    )
    try:
        out, err = process.communicate(timeout=timeout)
    except subprocess.TimeoutExpired:
        os.killpg(process.pid, signal.SIGKILL)
        raise AssertionError("the real-pi smoke hung; the watchdog should have ended it")
    return subprocess.CompletedProcess(argv, process.returncode, out, err)


@pytest.mark.slow
@pytest.mark.timeout(0)
def test_a_real_council_reviews_the_toy_project_and_exits_zero(tmp_path):
    """Planted bugs, 2 seats + a chair, 2 rounds, summary verbosity (the test reads `run.json`) → exit 0."""
    runs = str(tmp_path / "runs")
    env = no_user_config(COUNCIL_RUNS_DIR=runs)
    result = _run(["review", "--project", TOY, "--allow-nested", "--rounds", "2", "--verbosity", "summary"], cwd=TOY, env=env, timeout=2400)
    assert result.returncode == 0, f"exit {result.returncode}\n{result.stderr[-2000:]}"

    run_dirs = [name for name in os.listdir(runs) if name != "sandbox"]
    assert len(run_dirs) == 1, run_dirs
    run_dir = os.path.join(runs, run_dirs[0])
    with open(os.path.join(run_dir, "run.json"), encoding="utf-8") as handle:
        manifest = json.load(handle)
    assert manifest["outcome"] in RESULTS, manifest["outcome"]
    assert manifest["rounds"] >= 1
    with open(os.path.join(run_dir, "report.md"), encoding="utf-8") as handle:
        report = handle.read()
    for heading in ("## Consensus findings", "## Never vetted", "## Round-by-round verdicts", "## Artifacts"):
        assert heading in report, f"{heading} missing from a real report"
    assert "src/cache.py" in report, "a real council read the real files"
    for base, record in manifest["members"].items():
        assert record["namespaces"], f"{base} recorded no namespace"
        assert record["prompts"] >= 1, f"{base} spent no prompts"
    assert manifest["survivor_pids"] == [], "a real run left a survivor behind"
