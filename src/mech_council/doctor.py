"""`mech-council doctor`: what a run needs on this host, checked without convening a council.

The text output is one line per check; `--json` is the same checks as one machine-readable
document, `ok` false when any check failed. Pi is probed with `--version`, the `auto`
providers with their own limit report; no council is convened and no prompt is spent.
"""

from __future__ import annotations

import json
import os
import sys
from dataclasses import dataclass, field
from typing import Any

from . import cli, probe
from . import config as config_mod

OK = "ok:   "
NOTE = "note: "
FAIL = "fail: "

#: status → the text line's prefix
PREFIX = {"ok": OK, "note": NOTE, "fail": FAIL}


HELP = """\
usage: mech-council doctor [flags]

Check what a run needs on this host: fork, the config, pi, the auto providers, the git a build
run stands on, the run's own import, the namespaces the sandbox stands on, and the runs root. No
council is convened and no prompt is spent: pi is probed with `--version`, an auto provider with
its limit report, the namespaces in a throwaway child.

flags:
  -p, --project <path>   project directory (default: the invoking cwd)
  -c, --config <file>    the only council.toml to read
      --json             one JSON document instead of the text lines: `ok` is false when any
                         check failed, and each check carries its status, its line and its facts
  -h, --help             show this help and exit

exit: 0 when nothing failed, 1 when a check failed
"""


@dataclass
class Check:
    """One check's outcome: what the text prints, and the facts a program reads back."""

    name: str
    status: str  # ok | note | fail
    line: str = ""
    extra: dict[str, Any] = field(default_factory=dict)

    def as_dict(self) -> dict[str, Any]:
        return {"check": self.name, "status": self.status, "line": self.line, **self.extra}


def main(argv: list[str]) -> int:
    try:
        parsed = cli.parse_inspect_flags(argv, "doctor")
    except cli.UsageError as failure:
        return cli.fail(str(failure))
    if parsed.help:
        sys.stdout.write(HELP)
        return 0
    try:
        project = cli.resolve_project(parsed.project)
        if not os.path.isdir(project):
            raise cli.UsageError(f"--project is not a directory: {parsed.project!r}")
        if parsed.config and not os.path.isfile(parsed.config):
            raise cli.UsageError(f"--config is not a file: {parsed.config!r}")
    except cli.UsageError as failure:
        return cli.fail(str(failure))
    checks = _checks(project, parsed)
    failed = any(check.status == "fail" for check in checks)
    if parsed.json:
        document = {"ok": not failed, "checks": [check.as_dict() for check in checks]}
        sys.stdout.write(json.dumps(document, indent=2, ensure_ascii=False) + "\n")
        return 1 if failed else 0
    lines = [PREFIX[check.status] + check.line for check in checks]
    print("\n".join(lines))
    if failed:
        print("doctor: a run would refuse here (see the fail lines)")
        return 1
    print("doctor: everything a run needs is in place")
    return 0


def _checks(project: str, parsed: cli.InspectArgs) -> list[Check]:
    environ = dict(os.environ)
    checks: list[Check] = []
    if refusal := cli.no_fork_refusal():
        checks.append(Check("fork", "fail", refusal))
    else:
        checks.append(Check("fork", "ok", "fork"))
    loaded = None
    shape: list[tuple[str, config_mod.Council | None, str | None]] = []
    paths, project_layer = cli.config_candidates(parsed.config, project, environ)
    if not any(os.path.isfile(path) for path in paths):
        checks.append(Check("config", "note", "config: no council.toml to read — `mech-council init` writes the user starter"))
    else:
        try:
            loaded = config_mod.load_layers(paths, project_layer=project_layer)
        except cli.ConfigError as failure:
            checks.append(Check("config", "fail", f"config: {failure}"))
        else:
            shape = _convene_all(loaded, project)
            checks.extend(_config(loaded, shape))
    checks.extend(_pi(loaded, shape, project))
    checks.extend(_providers(loaded, shape))
    checks.extend(_git(shape, project))
    checks.extend(_run_import())
    checks.extend(_namespaces())
    checks.extend(_runs_root(project))
    if nested := cli.check_nested_guard(False, environ):
        checks.append(Check("nested", "note", nested))
    return checks


def _convene_all(loaded: config_mod.ConfigFile, project: str) -> list[tuple[str, config_mod.Council | None, str | None]]:
    """Each named council, as-is: its shape when it convenes, or the refusal when it does not."""
    shape: list[tuple[str, config_mod.Council | None, str | None]] = []
    for name in loaded.names():
        try:
            council = config_mod.convene_without_pi(loaded, name, cli.Args(), project, namespaces_available=cli.sandbox_supported())
        except cli.ConfigError as failure:
            shape.append((name, None, str(failure)))
        else:
            shape.append((name, council, None))
    return shape


def _config(loaded: config_mod.ConfigFile, shape: list[tuple[str, config_mod.Council | None, str | None]]) -> list[Check]:
    names = loaded.names()
    templates = [name for name in loaded.councils if name.startswith(config_mod.TEMPLATE_PREFIX)]
    good = [name for name, council, _refusal in shape if council is not None]
    checks: list[Check] = []
    if good:
        line = f"config: {loaded.where} — {len(good)} convenable council(s): {', '.join(good)}"
        if templates:
            line += f" + {len(templates)} template(s)"
        checks.append(
            Check(
                "config",
                "ok",
                line,
                {
                    "where": list(loaded.paths),
                    "councils": good,
                    "templates": templates,
                    "not_convenable": {name: refusal for name, _council, refusal in shape if refusal is not None},
                },
            )
        )
    else:
        reason = "every name is a template (extended, never convened)" if not names else "see the notes"
        line = f"config: {loaded.where} — no council convenes: {reason}"
        checks.append(Check("config", "fail", line, {"where": list(loaded.paths), "reason": reason}))
    for name, _council, refusal in shape:
        if refusal is not None:
            checks.append(Check("config", "note", refusal, {"council": name}))
    if len(loaded.paths) > 1 and loaded.project_layer in loaded.paths:
        line = f"{loaded.project_layer} replaces any council of the same name in the other layer"
        checks.append(Check("config", "note", line, {"project_layer": loaded.project_layer}))
    return checks


def _pi(loaded: config_mod.ConfigFile | None, shape: list[tuple[str, config_mod.Council | None, str | None]], project: str) -> list[Check]:
    """The pis a run could probe: each distinct `pi_cli` the councils resolve to, plus `pi` on
    PATH when none is stated. A council that fails to convene is skipped — its run refuses first."""
    probes: set[tuple[str | None, bool]] = set()
    if loaded is not None:
        for name, council, _refusal in shape:
            if council is None:
                continue
            by_layer = config_mod.stated_by(loaded, name, council.extends, "pi_cli")
            probes.add((council.pi_cli or None, by_layer is not None and by_layer == loaded.project_layer))
    if not probes:
        probes = {(None, False)}
    checks: list[Check] = []
    for value, stated in sorted(probes, key=lambda pair: (pair[0] is not None, pair[0] or "")):
        try:
            pi_cli, version = config_mod.resolve_pi(value, project, from_project=stated)
        except cli.ConfigError as failure:
            checks.append(Check("pi", "fail", f"pi: {failure}"))
        else:
            shown = f" — pi_cli = {value!r}" if value else ""
            checks.append(
                Check("pi", "ok", f"pi {version} ({pi_cli}){shown}", {"pi": pi_cli, "version": version, "pi_cli": value, "stated": stated})
            )
    return checks


def _providers(loaded: config_mod.ConfigFile | None, shape: list[tuple[str, config_mod.Council | None, str | None]]) -> list[Check]:
    """The `auto` providers a run would read, and whether they answer right now."""
    if loaded is None:
        return []
    used: set[str] = set()
    for _name, council, _refusal in shape:
        if council is not None:
            used.update(spec.provider for spec in (*council.agents, council.chair) if spec.provider)
    checks: list[Check] = []
    for name, table in sorted(loaded.providers.items()):
        if table.get("max_concurrency") != config_mod.AUTO or name not in used:
            continue
        limit, reason = probe.probe(name)
        if limit is None:
            checks.append(
                Check(
                    "provider",
                    "note",
                    f"provider {name!r} (auto): reports no limit ({reason}) — a run would leave it uncapped",
                    {"provider": name, "limit": None, "reason": reason},
                )
            )
        else:
            line = f"provider {name!r} (auto): takes {limit} request(s) at once"
            checks.append(Check("provider", "ok", line, {"provider": name, "limit": limit}))
    return checks


def _git(shape: list[tuple[str, config_mod.Council | None, str | None]], project: str) -> list[Check]:
    """The git a build council stands on: a fix run needs git and a repo, an implement run notes their absence."""
    from . import startup

    fixers: list[config_mod.Council] = []
    build_council = False
    for _name, council, _refusal in shape:
        if council is None:
            continue
        if council.mode == "fix":
            fixers.append(council)
            build_council = True
        elif council.mode == "implement":
            build_council = True
    if not build_council:
        return []
    state = startup.git_state(project)
    if state is None:
        if fixers:
            return [Check("git", "fail", "git: not reachable — a fix run would refuse here", {"reachable": False})]
        return [Check("git", "note", "git: not reachable — an implement run's diff reads the tree directly", {"reachable": False})]
    if not state["inside"]:
        if fixers:
            reason = (
                "a fix run commits each verified finding"
                if any(council.commit for council in fixers)
                else "a fix run rolls a blocked finding back to its pre-tree"
            )
            return [
                Check(
                    "git",
                    "fail",
                    f"git: {project} is not a git repo — {reason}, so it needs one",
                    {"reachable": True, "repo": False},
                )
            ]
        return [
            Check(
                "git",
                "note",
                f"git: {project} is not a git repo — an implement run's diff reads the tree directly",
                {"reachable": True, "repo": False},
            )
        ]
    extra: dict[str, Any] = {"reachable": True, "repo": True, "branch": state["branch"]}
    if state["dirty"] is not None:
        extra["dirty"] = state["dirty"]
    checks = [Check("git", "ok", f"git: on branch {state['branch']!r}", extra)]
    if state["dirty"]:
        checks.append(Check("git", "note", "git: the tree is dirty — a build run would refuse without --dirty", {"dirty": True}))
    return checks


def _run_import() -> list[Check]:
    """What a run loads at start: `mech_council.run` and, with it, every report renderer."""
    from importlib import import_module

    try:
        import_module("mech_council.run")
    except Exception as failure:
        return [Check("run_import", "fail", f"run import: {type(failure).__name__}: {failure}")]
    return [Check("run_import", "ok", "run import: mech_council.run loads — every report renderer with it")]


def _namespaces() -> list[Check]:
    if sys.platform != "linux":
        line = f"{sys.platform!r}: no namespaces here — a run works in place (the members share the project)"
        return [Check("namespaces", "note", line, {"platform": sys.platform})]
    worked, detail = _unshare_probe()
    if worked:
        checks = [Check("namespaces", "ok", "namespaces: unshare(CLONE_NEWUSER|CLONE_NEWNS) works")]
    else:
        checks = [
            Check(
                "namespaces",
                "fail",
                f"namespaces: {detail} — a run would refuse here; pass --in-place (on Debian/Ubuntu set "
                "kernel.unprivileged_userns_clone=1; in Docker allow unshare in the seccomp profile)",
                {"detail": detail},
            )
        ]
    if note := cli.proc_clearing_note(in_place=False):
        checks.append(Check("namespaces", "note", note))
    return checks


def _unshare_probe() -> tuple[bool, str]:
    """The run's own first step, in a throwaway child: unshare(CLONE_NEWUSER|CLONE_NEWNS)."""
    from .sandbox import mount

    try:
        pid = os.fork()
    except OSError as failure:
        return False, f"fork: {os.strerror(failure.errno or 0)}"
    if pid == 0:
        try:
            mount.unshare(mount.CLONE_NEWUSER | mount.CLONE_NEWNS)
        except OSError as failure:
            os._exit(128 + (failure.errno or 1))
        os._exit(0)
    _pid, status = os.waitpid(pid, 0)
    if os.WIFEXITED(status) and os.WEXITSTATUS(status) == 0:
        return True, ""
    if os.WIFEXITED(status):
        errno = os.WEXITSTATUS(status) - 128
        detail = os.strerror(errno) if 0 < errno < 256 else f"exit {os.WEXITSTATUS(status)}"
        return False, f"unshare(2) failed: {detail}"
    return False, "the probe child was signalled"


def _runs_root(project: str) -> list[Check]:
    from . import prune

    try:
        runs_dir = cli.runs_root_from_env(dict(os.environ))
    except cli.ConfigError as failure:
        return [Check("runs_root", "fail", f"runs root: {failure}")]
    if cli.is_within(runs_dir, project):
        line = f"runs root: {runs_dir} is inside the project — a run would refuse (point COUNCIL_RUNS_DIR elsewhere)"
        return [Check("runs_root", "fail", line, {"path": runs_dir})]
    if os.path.isdir(runs_dir):
        count = prune.run_count(runs_dir)
        if count:
            return [
                Check(
                    "runs_root",
                    "ok",
                    f"runs root: {runs_dir} — {count} run(s) · `mech-council prune` clears the old ones",
                    {"path": runs_dir, "runs": count},
                )
            ]
        return [Check("runs_root", "ok", f"runs root: {runs_dir}", {"path": runs_dir, "runs": 0})]
    holder = runs_dir
    while holder and not os.path.isdir(holder):
        holder = os.path.dirname(holder)
    if not holder or not os.access(holder, os.W_OK | os.X_OK):
        return [
            Check(
                "runs_root",
                "fail",
                f"runs root: {runs_dir} cannot be created (the nearest existing directory {holder or '/'} is not writable)",
                {"path": runs_dir},
            )
        ]
    return [Check("runs_root", "ok", f"runs root: {runs_dir} (created on first run)", {"path": runs_dir, "runs": None})]
