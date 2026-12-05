# mech-council

<p align="center">
  <img src="https://raw.githubusercontent.com/ConnorPietrasik/mech-council/master/council.png" alt="mech-council">
</p>


A council of coding agents that reviews a project, plans a task, implements one — or fixes a review's findings.

`mech-council` convenes a council that you describe in a `council.toml` file (seats and a chair, each a [`pi`](https://github.com/earendil-works/pi) session on any model and provider you like). The seats read your code, argue about it, and have to sign off; the chair merges duplicate findings, compares plans and notices when a seat is not making any progress. At the end of the run you receive a report with the findings.

I use review pretty often and find it very helpful for finding out of the way bugs, and plan can be helpful... tbh haven't really used the other two but added because I had the idea.

The full documentation is in [docs/mech-council.md](https://github.com/ConnorPietrasik/mech-council/blob/master/docs/mech-council.md).

## Requirements

- Python 3.14 or above
- `pi` on your `PATH`, or a `pi_cli` path configured in `council.toml`
- Linux with unprivileged user and mount namespaces (to sandbox the members). On Debian/Ubuntu unprivileged user namespaces require `kernel.unprivileged_userns_clone=1`; for Docker you need a seccomp profile that allows `unshare(2)`. A host without namespaces will run in place with a note. A Linux that has a broken `unshare(2)` will refuse the run and suggest `--in-place`. A host that can't fork has no chance.

## Install

```sh
pipx install mech-council
mech-council --help
```

## Quick start

```sh
mech-council init   # writes your user council.toml ($COUNCIL_CONFIG, else $XDG_CONFIG_HOME/council/council.toml, else ~/.config/council/council.toml) that serves all your projects
```

The starter config has councils for `review`, `plan`, `build` (implement) and `fixit` (fix). No seat has a `provider` or `model` set, so every seat will use whatever pi is configured with (set them per seat if you want to send one to something else). `init` won't replace an existing file (pass `mech-council init --overwrite`).

```sh
mech-council review  # from any project (or `mech-council -g "focus on the parser" review`)
mech-council plan
```

`mech-council list` shows the councils a config offers; `mech-council doctor` checks what a run needs; `mech-council prune` removes runs the root doesn't need anymore. `list` and `doctor` take `--json`.

For a custom council write the minimal one to `<project>/council.toml` (2 seats and a chair; `provider` and `model` optional — without them a seat uses whatever pi is configured with):

```toml
[councils.review]
mode = "review"
goal = "Find what should be fixed in this project."

[councils.review.chair]
name = "Chair"

[[councils.review.agents]]
name = "Metic"
persona = "You hunt correctness bugs."

[[councils.review.agents]]
name = "Senior"
persona = "Smallest change that satisfies the goal."
```

```sh
mech-council review  # or `mech-council -g "focus on the parser" review`
```

The console narration goes to stdout, usage errors to stderr. The report is printed last, after a blank line.

## The checkpoint

The run parks here when the council has questions for you. The rules around these lines are in [the docs](https://github.com/ConnorPietrasik/mech-council/blob/master/docs/mech-council.md#the-checkpoint).

```
H1: keep it 30 days          # an answer is authoritative (and buys you a round)
H1: 2                        # takes that option as-is; with a qualifier, answer in your own words
explain H2: what breaks?     # routes your question to the seat that asked
Metic: does it have a bound? # direct message to a seat (or the chair): prose in, prose out;
                             # doesn't change the docket or reach any other seat
skip                         # decline everything on the table
skip H1 H2                   # decline these two, answer the rest
                             # a blank line ends the checkpoint
```

## Development

```sh
pip install -e ".[test,dev]"
pytest tests -q              # offline: fake pi, real namespaces, real mounts
pytest tests/test_sandbox.py -q -rs
pytest tests -m slow         # spends tokens: one real pi review of testdata/toy-project
python -m ruff check .
python -m ruff format --check .
python -m mypy               # over src and tests
```

The offline suite drives the real orchestrator/sandbox/RPC/dispose paths against a scripted fake pi. Only the tests under the `sandbox` family have a ground requirement: the fixture lower has to be on a plain filesystem (ext4 or tmpfs, like a member's `$TMPDIR`). You can point `COUNCIL_TEST_FS` at a plain directory to choose it explicitly. Its one `/proc` case asserts the unprivileged half only and skips at uid 0 or with `CAP_SYS_PTRACE` (naming the uid rule in [`The sandbox`](https://github.com/ConnorPietrasik/mech-council/blob/master/docs/mech-council.md#the-sandbox)), but still asserts everything it can prove there. Everything else (including `test_in_place.py`) runs on any POSIX host that can fork (the namespace-sweep cases in `test_process.py` need the same `unshare(2)` as the sandbox).

GitHub Actions runs ruff, mypy and the offline suite on every push to `master` and every pull request ([`ci.yml`](https://github.com/ConnorPietrasik/mech-council/blob/master/.github/workflows/ci.yml)), then runs the suite again from an unpacked sdist (`pytest -m slow` stays out of it). Tagging a release publishes it ([`publish.yml`](https://github.com/ConnorPietrasik/mech-council/blob/master/.github/workflows/publish.yml)): the suite on the tagged commit, a build whose version has to match the tag, then the upload through PyPI's trusted publishing.

## License

`mech-council` — a council of coding agents that review a project or plan a task together.

Copyright (C) 2026 Connor Pietrasik <connorgpietrasik@gmail.com>

This program is free software: you can redistribute it and/or modify it under the terms of the GNU General Public License as published by the Free Software Foundation, either version 3 of the License, or (at your option) any later version. See [LICENSE](https://github.com/ConnorPietrasik/mech-council/blob/master/LICENSE).
