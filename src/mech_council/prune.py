"""`mech-council prune`: the runs the runs root no longer needs, by count or age.

A run is its directory in the runs root and the sandbox directory under `sandbox/` that shares
its name; a slot whose run is already gone is an orphan, and goes too. Only directories named
like a run are ever touched; a run whose orchestrator is still alive is skipped.
"""

from __future__ import annotations

import contextlib
import json
import os
import re
import shutil
import stat
import sys
import time
from dataclasses import dataclass
from functools import cached_property

from . import cli, suggest

#: the newest runs a bare `prune` keeps
DEFAULT_KEEP = 3

#: a run's directory name: the stamp the run was claimed under, then the project's slug
RUN_NAME = re.compile(r"^\d{8}T\d{6}-.+$")

DAY_S = 86400.0


@dataclass
class RunEntry:
    name: str
    mtime: float
    runs_dir: str

    @cached_property
    def size(self) -> int:
        """The run directory and the sandbox directory under its name, together; walked when first asked."""
        size = _dir_size(os.path.join(self.runs_dir, self.name))
        sandbox = os.path.join(self.runs_dir, "sandbox", self.name)
        if os.path.isdir(sandbox):
            size += _dir_size(sandbox)
        return size


@dataclass
class PruneArgs:
    runs_root: str | None = None
    keep: int = DEFAULT_KEEP
    older_than: float | None = None
    dry_run: bool = False
    help: bool = False


HELP = """\
usage: mech-council prune [flags]

Delete old runs from the runs root: the newest --keep are kept, the rest are removed with the
sandbox directory that shares their name; a sandbox slot whose run is already gone goes too.
A run whose orchestrator is still alive is skipped, and only directories named like a run
(`YYYYmmddTHHMMSS-<project>`) are ever touched.

flags:
  --runs-root <path>       the runs root (default: $COUNCIL_RUNS_DIR, else $XDG_CACHE_HOME/council/runs, else ~/.cache/council/runs)
      --keep <N>           keep the newest N runs (default 3; 0 keeps none)
      --older-than <days>  only delete runs that ended more than N days ago
      --dry-run            print what would be deleted, delete nothing
  -h, --help               show this help and exit

exit: 0, 1 a removal failed, 2 usage error
"""


def main(argv: list[str]) -> int:
    try:
        args = parse(argv)
    except cli.UsageError as failure:
        return cli.fail(str(failure))
    if args.help:
        sys.stdout.write(HELP)
        return 0
    try:
        runs_dir = os.path.realpath(args.runs_root) if args.runs_root else cli.runs_root_from_env(dict(os.environ))
    except cli.ConfigError as failure:
        return cli.fail(str(failure))
    if not os.path.isdir(runs_dir):
        print(f"nothing to prune: {runs_dir} does not exist")
        return 0
    entries = run_entries(runs_dir)
    orphans = _orphan_slots(runs_dir)
    if not entries and not orphans:
        print(f"nothing to prune: no runs in {runs_dir}")
        return 0
    if not entries:
        print(f"no runs in {runs_dir}")
    else:
        print(f"runs root: {runs_dir} — {len(entries)} run(s)")
    cutoff = None if args.older_than is None else time.time() - args.older_than * DAY_S
    skipped: list[RunEntry] = []
    prunable: list[RunEntry] = []
    for index, entry in enumerate(entries):
        if index < args.keep:
            continue
        if cutoff is not None and entry.mtime > cutoff:
            continue
        if _alive_pid(os.path.join(runs_dir, entry.name)):
            skipped.append(entry)
            continue
        prunable.append(entry)
    for entry in skipped:
        print(f"skipped: {entry.name} (still running)")
    if not prunable and not orphans:
        print("nothing to prune" + (f": {len(skipped)} still running" if skipped else ""))
        return 0
    if args.dry_run:
        total = sum(entry.size for entry in prunable) + sum(size for _name, size in orphans)
        print(f"would prune: {len(prunable)} run(s), {size_str(total)}")
        for entry in prunable:
            print(f"  {entry.name} · {size_str(entry.size)}")
        for name, size in orphans:
            print(f"  orphaned {name} · {size_str(size)}")
        return 0
    freed = 0
    pruned = 0
    failed = 0
    for entry in prunable:
        size = entry.size  # walked before the deletion empties the directory
        run_dir = os.path.join(runs_dir, entry.name)
        sandbox_dir = os.path.join(runs_dir, "sandbox", entry.name)
        try:
            # the slot first: a failure leaves the run behind, never an orphan slot
            if os.path.isdir(sandbox_dir):
                shutil.rmtree(sandbox_dir)
            shutil.rmtree(run_dir)
        except OSError as failure:
            print(f"could not remove {entry.name}: {failure}")
            failed += 1
            continue
        pruned += 1
        freed += size
        print(f"pruned {entry.name} · {size_str(size)}")
    for name, size in orphans:
        try:
            shutil.rmtree(os.path.join(runs_dir, "sandbox", name))
        except OSError as failure:
            print(f"could not remove the orphaned sandbox {name}: {failure}")
            failed += 1
            continue
        print(f"orphaned {name} · {size_str(size)}")
    with contextlib.suppress(OSError):
        os.rmdir(os.path.join(runs_dir, "sandbox"))
    print(f"pruned: {pruned} run(s), {size_str(freed)} · kept: {len(entries) - pruned}")
    return 1 if failed else 0


def run_entries(runs_dir: str) -> list[RunEntry]:
    """The runs in the root, newest first: the directories named like a run; sizes are walked only when asked."""
    return [RunEntry(name=name, mtime=mtime, runs_dir=runs_dir) for name, mtime in _run_scan(runs_dir)]


def run_count(runs_dir: str) -> int:
    """How many runs the root holds, without walking them."""
    return len(_run_scan(runs_dir))


def _orphan_slots(runs_dir: str) -> list[tuple[str, int]]:
    """The `sandbox/` slots named like a run whose run directory is gone — a setup that died,
    a removal that failed halfway — as (name, size)."""
    out: list[tuple[str, int]] = []
    sandbox = os.path.join(runs_dir, "sandbox")
    try:
        names = os.listdir(sandbox)
    except OSError:
        return out
    for name in sorted(names):
        if not RUN_NAME.match(name) or os.path.isdir(os.path.join(runs_dir, name)):
            continue
        path = os.path.join(sandbox, name)
        try:
            info = os.lstat(path)  # a symlink is not a slot
        except OSError:
            continue
        if stat.S_ISDIR(info.st_mode):
            out.append((name, _dir_size(path)))
    return out


def _run_scan(runs_dir: str) -> list[tuple[str, float]]:
    """The run directories in the root as (name, mtime), newest first."""
    out: list[tuple[str, float]] = []
    try:
        names = os.listdir(runs_dir)
    except OSError:
        return out
    for name in names:
        if not RUN_NAME.match(name):
            continue
        path = os.path.join(runs_dir, name)
        try:
            info = os.lstat(path)  # a symlink named like a run is not a run
        except OSError:
            continue
        if stat.S_ISDIR(info.st_mode):
            out.append((name, info.st_mtime))
    out.sort(key=lambda item: item[1], reverse=True)
    return out


def _dir_size(path: str) -> int:
    total = 0
    for root, _dirs, files in os.walk(path):
        for name in files:
            with contextlib.suppress(OSError):
                total += os.path.getsize(os.path.join(root, name))
    return total


def size_str(total: int) -> str:
    value = float(total)
    for unit in ("B", "KiB", "MiB", "GiB"):
        if value < 1024:
            return f"{int(value)} B" if unit == "B" else f"{value:.1f} {unit}"
        value /= 1024
    return f"{value:.1f} TiB"


def _alive_pid(run_dir: str) -> int | None:
    """The run's orchestrator pid when it is still alive, else None. A pid the run.json cannot
    supply — a quiet run, a manifest never written — guards nothing; the run's own newness is
    what keeps it under --keep."""
    try:
        with open(os.path.join(run_dir, "run.json"), encoding="utf-8") as handle:
            data = json.load(handle)
        pid = data.get("pids", {}).get("orchestrator")
    except OSError, ValueError, AttributeError:
        return None
    if not isinstance(pid, int) or pid < 2:
        return None
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return None
    except PermissionError:
        return pid
    return pid


def parse(argv: list[str]) -> PruneArgs:
    args = PruneArgs()
    i = 0
    while i < len(argv):
        token = argv[i]
        i += 1
        if token in ("-h", "--help"):
            args.help = True
            return args
        name, inline = token, None
        if token.startswith("--") and "=" in token:
            name, inline = token.split("=", 1)
        if name in ("--runs-root", "--keep", "--older-than"):
            if inline is None:
                if i >= len(argv):
                    raise cli.UsageError(f"{name} wants a value")
                inline = argv[i]
                i += 1
            if name == "--runs-root":
                args.runs_root = inline
            elif name == "--keep":
                args.keep = _count(inline)
            else:
                args.older_than = _days(inline)
        elif name == "--dry-run":
            if inline is not None:
                raise cli.UsageError("--dry-run is a flag: it does not take a value")
            args.dry_run = True
        elif not token.startswith("-"):
            raise cli.UsageError(f"prune accepts no positionals: {token!r}")
        else:
            hint = suggest.suggest(name.lstrip("-"), ["runs-root", "keep", "older-than", "dry-run", "help"])
            extra = f" (did you mean {hint}?)" if hint else ""
            raise cli.UsageError(f"unknown flag {name!r} for prune{extra}")
    return args


def _count(raw: str) -> int:
    text = raw.strip()
    if not text.isdigit():
        raise cli.UsageError(f"--keep wants a whole number of 0 or more, not {raw!r}")
    return int(text)


def _days(raw: str) -> float:
    try:
        value = float(raw.strip())
    except ValueError:
        raise cli.UsageError(f"--older-than wants a number of days, not {raw!r}") from None
    if value < 0 or value != value or value == float("inf"):
        raise cli.UsageError(f"--older-than wants 0 or more days, not {raw!r}")
    return value
