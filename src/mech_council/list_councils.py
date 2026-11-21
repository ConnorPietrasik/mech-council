"""`mech-council list`: what the resolved config offers, read the way a run would read it.

The text output is one block per council; `--json` is the same content as one machine-readable
document, with the full goal and every seat's provider, model and builder role.
"""

from __future__ import annotations

import json
import os
import sys
from typing import Any

from . import cli
from . import config as config_mod

#: how much of a goal's first line reaches the text listing
GOAL_WIDTH = 100


HELP = """\
usage: mech-council list [flags]

List the councils the config offers, in the order the config writes them: the user
council.toml with <project>/council.toml layered over it. A `_` name is a template:
extended via `extends`, never convened. A council that does not convene as-is (no
flags) is listed with the reason.

flags:
  -p, --project <path>   project directory (default: the invoking cwd)
  -c, --config <file>    the only council.toml to read (nothing layers under it)
      --json             one JSON document instead of the text lines: the config files, the
                         project layer, and one record per council — the goal untruncated, the
                         seats' provider and model, the effective knobs that differ from the
                         built-in, and the file each council comes from
  -h, --help             show this help and exit

exit: 0 when nothing failed, 1 when the config could not be read
"""


def main(argv: list[str]) -> int:
    try:
        parsed = cli.parse_inspect_flags(argv, "list")
    except cli.UsageError as failure:
        return cli.fail(str(failure))
    if parsed.help:
        sys.stdout.write(HELP)
        return 0
    try:
        record = _record(parsed)
    except cli.UsageError as failure:
        return cli.fail(str(failure))
    except cli.ConfigError as failure:
        sys.stderr.write(f"{failure}\n")
        return 1
    if parsed.json:
        sys.stdout.write(json.dumps(record, indent=2, ensure_ascii=False) + "\n")
    else:
        print(_render(record))
    return 0


def _record(parsed: cli.InspectArgs) -> dict[str, Any]:
    project = cli.resolve_project(parsed.project)
    if not os.path.isdir(project):
        raise cli.UsageError(f"--project is not a directory: {parsed.project!r}")
    if parsed.config and not os.path.isfile(parsed.config):
        raise cli.UsageError(f"--config is not a file: {parsed.config!r}")
    paths, project_layer = cli.config_candidates(parsed.config, project, dict(os.environ))
    loaded = config_mod.load_layers(paths, project_layer=project_layer)
    return {
        "config": list(loaded.paths),
        "project_layer": loaded.project_layer,
        "councils": [_council(name, loaded, project) for name in loaded.councils],
    }


def _council(name: str, loaded: config_mod.ConfigFile, project: str) -> dict[str, Any]:
    """One council's record: its effective shape when it convenes, or the refusal when it does not."""
    template = name.startswith(config_mod.TEMPLATE_PREFIX)
    try:
        council = config_mod.convene_without_pi(loaded, name, cli.Args(), project, namespaces_available=cli.sandbox_supported())
    except cli.ConfigError as failure:
        return {"name": name, "template": template, "convenable": False, "refusal": str(failure)}
    show_role = council.mode in ("implement", "fix")
    return {
        "name": name,
        "template": template,
        "convenable": True,
        "mode": council.mode,
        "goal": council.goal,
        "roster": [_seat(spec, role=show_role) for spec in council.agents],
        "chair": _seat(council.chair, role=False),
        "providers": _providers(loaded, council),
        "knobs": _knobs(council),
        "extends": list(council.extends),
        "source": loaded.supplied_by(name),
    }


def _seat(spec: config_mod.MemberSpec, *, role: bool) -> dict[str, Any]:
    out: dict[str, Any] = {"name": spec.name, "provider": spec.provider, "model": spec.model}
    if role:
        out["role"] = spec.role
    return out


def _providers(loaded: config_mod.ConfigFile, council: config_mod.Council) -> dict[str, Any]:
    """The `[providers]` entries the roster uses, as stated — `list` never probes, so `auto` stays `auto`."""
    used = {spec.provider for spec in (*council.agents, council.chair) if spec.provider}
    return {name: loaded.providers[name].get("max_concurrency") for name in sorted(loaded.providers) if name in used}


def _knobs(council: config_mod.Council) -> dict[str, Any]:
    """The effective knobs that differ from the built-in defaults, in the order a config states them."""
    effective: dict[str, Any] = {
        "max_rounds": council.max_rounds,
        "grace_rounds": council.grace_rounds,
        "seconding": council.seconding,
        "watchdog_sec": council.watchdog_sec,
        "planning_rounds": council.planning_rounds,
        "fix_budget": council.fix_budget,
        "replans": council.replans,
        "planner": council.planner,
        "reviewer": council.reviewer,
        "review": council.review,
        "commit": council.commit,
        "chair_timeout_sec": council.chair_timeout_sec,
        "verbosity": cli.VERBOSITY_LEVELS[council.verbosity],
        "report_format": council.report_format,
        "pi_cli": council.pi_cli or None,
        "sandbox_mib": council.sandbox_mib,
        "in_place": council.in_place,
        "human": council.human,
    }
    return {key: value for key, value in effective.items() if value != config_mod.BUILTIN_DEFAULTS[key]}


def _render(record: dict[str, Any]) -> str:
    out = [f"councils from {' and '.join(record['config'])}:"]
    if record["project_layer"] is not None:
        others = " and ".join(path for path in record["config"] if path != record["project_layer"])
        if others:
            out.append(f"note: {record['project_layer']} replaces any council of the same name in {others}")
    out.append("")
    for entry in record["councils"]:
        out.extend(_block(entry))
        out.append("")
    return "\n".join(out).rstrip()


def _block(entry: dict[str, Any]) -> list[str]:
    if not entry["convenable"]:
        if entry["template"]:
            return [f"{entry['name']} · template", f"  not convenable as-is: {entry['refusal']}"]
        return [f"{entry['name']} · not convenable", f"  as-is: {entry['refusal']}"]
    lines = [f"{entry['name']} · {entry['mode']}" + (" · template (extended, never convened)" if entry["template"] else "")]
    lines.append(f"  goal: {_goal(entry['goal'])}")
    lines.append(f"  roster: {_roster(entry)}")
    if entry["providers"]:
        lines.append(f"  providers: {_kv(entry['providers'])}")
    if entry["knobs"]:
        lines.append(f"  knobs: {_kv(entry['knobs'])}")
    if entry["extends"]:
        lines.append(f"  extends: {' → '.join(entry['extends'])}")
    lines.append(f"  source: {entry['source']}")
    return lines


def _kv(pairs: dict[str, Any]) -> str:
    return " · ".join(f"{key} = {_toml(value)}" for key, value in pairs.items())


def _goal(goal: str | None) -> str:
    if not goal:
        return "(none)"
    line = next((line.strip() for line in goal.splitlines() if line.strip()), "")
    return line if len(line) <= GOAL_WIDTH else line[: GOAL_WIDTH - 1] + "…"


def _roster(entry: dict[str, Any]) -> str:
    return ", ".join(_seat_text(spec) for spec in entry["roster"]) + f" · chair: {_seat_text(entry['chair'])}"


def _seat_text(spec: dict[str, Any]) -> str:
    seat = f"{spec['name']} ({spec['provider']}/{spec['model']})" if spec["model"] else spec["name"]
    if spec.get("role") and spec["role"] != "both":
        seat += f" · {spec['role']}"
    return seat


def _toml(value: object) -> str:
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, str):
        return f'"{value}"'
    return str(value)
