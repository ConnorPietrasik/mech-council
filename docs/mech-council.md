# mech-council documentation

## How a run works

1. **Phase 0**: all seats receive the same input (not even their own names or IDs). This requests findings (review mode) or a proposed approach (plan mode)
2. **Merge**: the chair removes duplicates (two seats reporting one defect are one entry with two reporters)
3. **Rounds**: all seats receive every open finding (item) and have to take a stance — `agree`, `disagree` (with evidence), `needs_human` or `abstain`. To be marked `agreed`, an item needs a majority; an objection with evidence will reopen a settled one. A seat that leaves an item unanswered is re-asked — up to four times in the round when its reply was unusable or incomplete, once when it simply skipped the item — and its silence is then recorded as a *declined* abstention
4. **You**: a seat's question is put to you only once a second seat backs it (`second`) — a peer can usually answer it from the workspace (`answer_question`), or the asker drops it again (`retract`); the chair's own question, its split in a plan run, is put to you unseconded. Two seats with one item raise one ask together, and the chair merges asks that want the same answer (askers, declared stops and peer answers move with it; wordings that didn't survive are recorded)
    - Only a **declared stop** (with `blocking: true` on the ask or `blocking_for: ["H1"]` on a peer's) stops the run — and a majority has to declare the same stop on the same ask
    - A seat that stances an item `needs_human` holds the *item* (reported as not fully vetted, and open to challenge), not the run — including when the seat's verdict is that the item is a question, not a defect: the correction rides in the stance note, and `agree` is not a stance on an item the seat's own note refutes
    - A planning council that can't converge on one direction stops the run by itself
    - Backed asks the run doesn't wait for are put to you when it would otherwise end; unbacked ones are only reported. Before that, the seats get a last look at them (a seat may answer one, back one, drop one, call a peer's answer to one it raised not enough, stance away from an item a peer's answer settled, or unsay a note of its own — and nothing else). Only a stance releases an item; dropping the ask raised on it doesn't. Letting go of an item drops the ask a `needs_human` raised on it (as does the council **settling the item** — the closure *is* the answer — unless a majority declared a stop on it, the only claim that outranks a closure). A settled item reaches you only as a stop at the bar
    - What a seat wants you to know about but not decide is a `note` — no second seat, nothing to answer
5. **Termination**: `consensus`, `needs_human`, `stalemate`, `round_limit_reached`, `converged_parked` or `unvetted` (every un-parked seat signed off but an open item didn't reach a disposition — no majority and no reasoned objection). When every open item is a standing `needs_human` hold, the run ends `converged_parked` that round: the council has done all it can do unaided, and the report names the items it parked rather than a failure to converge. A parked seat waits on the human rather than its own sign-off, so it never counts as unsigned; a `stalemate` or `round_limit_reached` reached with the park standing reads as `converged_parked` the same way. In a run with no human, the chair then consolidates, for each parked item, the council's default — what stands if the owner never answers — and the written-in assumption when a seat wrote one, and its report carries them under the item. A run with a human parks on the human's own verdicts and takes no such default. Once every un-parked seat has signed off, an open effective-blocking question outranks any work still moving, in every mode: the run ends `needs_human` if it stands unanswered. A question still standing at the round limit is asked while grace remains: every answer buys the seats one more round to plan against it (`grace_rounds`). A question the run put to you and you passed over is reported `unanswered`; only one the run never put to you is `unasked`

The chair doesn't take a stance or get a roster ID (it can't move the majority bar). It merges findings, folds asks that want the same answer, compares plans in a plan run, consolidates the council's defaults when a no-human run parks, and judges the watchdog digest. It asks you one question of its own (the council's split when a plan run won't converge on one direction); everything else is from a seat.

## The checkpoint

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

A direct message costs the named seat one prompt and gets a prose reply just for you. It is delivered where the run reads your input (at once while the run is parked, at the next boundary while it works) when the named seat is idle (the chair waits out its watchdog ask rather than refuse you).

Your last word about a question is your word on it: an answer takes back a declined one, a decline withdraws an answered one (until the answer is applied; after that, the id answers nothing). From the next round on, your answer is authoritative in the docket every seat is shown — but only the seats settle the run: a council that keeps planning around your answer ends in `stalemate` or the round limit (the report says so).

Any of those lines can be typed **while the seats are working** (an answer is read at the next round boundary — already in the next docket the seats get — and buys a round exactly like a checkpoint answer does, with the same grace budget: an answer typed after the grace is spent is recorded and reported but buys no round. `skip` declines the asks open at that moment; `explain H1` is asked at that boundary when no other ask is in flight).

Only backed questions show up here (with `seconding` off, all open questions are put to you). Ones no second seat wanted are in the report (and in `human_input.json`, when the verbosity keeps it — `detail` up), marked `unseconded`; an ask a seat answered in your place is marked `settled` (with that answer); an ask about an item the council settled is reported `moot` (it was never going to be asked).

Notes (`N1`) print once (at the next checkpoint) and are listed again in the report.

## Interrupting a run

`Ctrl+C` once stops the deliberation but still writes the report. A second time kills the members and ends the run within two seconds (the report may not land).

A run in the background takes the first press as a `SIGINT` to the **orchestrator** (the pid the log's `signals:` line names at start, or `pids.orchestrator` in the run's `run.json` (`pids.supervisor` relays any signal it receives, so either python process is a safe target)). Send it once and wait: the ask in flight is interrupted right away and the report is written before the process exits (code 130). A `SIGINT` aimed at the shell that launched the run is ignored (a shell in the background ignores `SIGINT`), so the run keeps working.

## What you get

The report is the one artifact every run writes (a plan run keeps the full deliberation behind its plan beside it as `report.md`: always when no direction shipped, from `detail` up when one did). The verbosity ladder governs the rest of the run directory — `quiet` (default) keeps the report and per-member stderr, each level adds one more artifact. Mostly for debugging:

| Level | Keeps |
|---|---|
| `quiet` | the report (plus per-member stderr in `agents/`) |
| `summary` | + `run.json` |
| `detail` | + `human_input.json` |
| `debug` | + `events.jsonl` |
| `full` | + verbatim protocol streams in `agents/` |

| File | What's in it |
|---|---|
| `report.md` / `plan.md` / `implementation.md` / `fix.md` | The result: consensus findings, what's not fully vetted and by whom, disputes verbatim, rejections with the notes that refuted them, the questions you never answered. Plan reports contain the settled surface instead (stages and gates, named assumptions, one line per decision point); implementation reports the crews, the adopted plan, the stage ledger, what landed and the decision points the run recorded; fix reports the gate, the finding ledger, what landed and the final check. `--format html` writes the same content to `report.html` / `plan.html` / `implementation.html` / `fix.html` instead, `--format json` writes the docket to `report.json` / `plan.json` / `implementation.json` / `fix.json` for a program to parse (below) |
| `report.md` beside `plan.md` (plan runs) | The full deliberation behind the plan: the direction's verdict, each decision point's debate and stances, the human input, the notes, the Q&A and the round verdicts. Always kept when no direction shipped; from `detail` up when one did. Never follows `--output` |
| `run.json` (`summary`+) | Config, roster, settings, pi version, every member's namespaces and prompt count, the write journal, the outcome, any process the cleanup left behind. An interrupted run adds where it stood and what a second signal gave up |
| `events.jsonl` (`debug`+) | The append-only event log: one JSON object per line for the whole run. The run never reads it back; it's yours to read |
| `human_input.json` (`detail`+) | Every question and its fate (who asked, who backed, who answered instead, did the run wait, and the answer or skip or reason it wasn't asked), plus every note (and the round it was shown at) and every direct message you sent (with its reply or failure) |
| `agents/` | Per-member stderr; verbatim transcripts (`full`) |

The run directory is `$COUNCIL_RUNS_DIR`, else `$XDG_CACHE_HOME/council/runs`, else `~/.cache/council/runs`; each run is a `<timestamp>-<project>` directory in it. The root keeps every run (and grows): `mech-council prune` removes old ones (default keeps the newest 3; `--keep N` changes the number, `--older-than N` (days) adds an age bound, `--dry-run` prints without deleting). A sandbox slot whose run is already gone (died on setup, removal failed halfway) is an orphan and goes too. A run whose orchestrator is alive is skipped (when its `run.json` names the pid — `summary` verbosity up; a quiet run writes no manifest and its newness under `--keep` is the guard). Nothing that isn't a run directory is ever touched.

### `--output`: the report somewhere else

`-o`/`--output <path>` writes the report to that path instead of into the run directory — one file moves there, nothing else follows (a plan run's deliberation `report.md` stays in the run directory with the rest). An existing directory keeps the mode's name (`-o docs/` → `docs/plan.md`); anything else is the file itself. `run.json` (`summary` verbosity up) stays in the run directory and names the path the report landed at.

```sh
mech-council review -o .              # writes ./report.md
mech-council review -o docs/REVIEW.md # writes exactly this file
```

The way to keep a result out of a container you are about to lose.

If the target exists, the run asks before replacing it. It refuses (and says so) when there is no terminal to answer from; `--overwrite` skips the question.

### `--format`: the report's format

`--format <md|html|json|both>` (config key `report_format`) selects the report's format. Default `md` — what every run has always written. `html` writes the same content as one self-contained page (`report.html` / `plan.html` / `implementation.html` / `fix.html` instead of the `.md` file): inline styles, a contents list, an outcome badge, no scripts or fetching; opens offline, prints cleanly. `json` writes the docket as one machine-readable document (`report.json` / `plan.json` / `implementation.json` / `fix.json` instead of the `.md` file): every item with its stances, severity and disposition, every question and its fate, the notes and messages, the mode's own record (a plan's approaches and backing, an implementation's crews and stages). Nothing styled or worded: a program reads it back. `both` writes the markdown and the page side by side. `run.json` (`summary` up) names them (`report` is the primary, `reports` has one entry per format written, `record` the plan run's deliberation file when the run keeps one).

```sh
mech-council review --format html          # writes report.html
mech-council review --format json          # writes report.json
mech-council plan --format both -o docs/   # writes docs/plan.md and docs/plan.html
```

A file `-o` target must match the format's extension; `-o <file>` with `--format both` is a usage error (two reports, one name).

## Exit codes

| Code | Meaning |
|---|---|
| `0` | A result was written (including `needs_human`, `unvetted`, `round_limit_reached`, `converged_parked`) |
| `1` | No result: bad config, unusable member, internal error, nested-council refusal, declined `--output` overwrite, report never landed, host that cannot fork |
| `2` | Usage error |
| `130`/`143` | Interrupted. The first press reports where the run stood, disposes every child, sweeps every namespace this run created and still writes the report (and `run.json`, `summary` up); a press a second later skips the waits, kills the members, and the process goes within two seconds — each press after that starts the two seconds over from there |

## Configuration

`[defaults]` states settings; `[councils.<name>]` overrides them. Flags override both. Precedence (lowest first): built-in default, `[defaults]`, the `extends` chain (nearest ancestor first), the council, the flags.

### Which files are read

Two files are read: the user council.toml (`$COUNCIL_CONFIG`, else `$XDG_CONFIG_HOME/council/council.toml`, else `~/.config/council/council.toml`) and `<project>/council.toml`. `mech-council init` writes the user file (refusing to replace one that is there; `--overwrite` replaces). A project's own file replaces any council of the same name in the other file and patches `[defaults]` key by key. Its `extends` can reach a parent stated in either file. `--config` names the only file read (nothing layers under it). A project's own file may not state a `pi_cli` inside that project (put that knob in the user file, or convene your own file with `--config`).

| Knob | Default | Meaning |
|---|---|---|
| `mode` | `review` | `review`, `plan` (a task plan), `implement` (a build that lands in the real tree) or `fix` (find-fix-commit). See [below](#implement-plan-build-review-in-place) |
| `goal` | (none) | The goal the seats are briefed with. Overridden by `--goal`. Required for a `plan` or `implement` council. Optional for a `fix` council: when stated it is the review crew's goal (steers the hunt); the builder seat takes its how from its persona |
| `max_rounds` | `10` | Round limit |
| `grace_rounds` | `1` | How many rounds past the limit an answer may buy. `0` ends the run at the limit with its questions unasked |
| `seconding` | `true` | Questions reach you only when a second seat backs one. `false` shows you every question the council left open |
| `human` | `blocking` | The run's posture toward the council's questions. `blocking` waits at a declared stop that reaches the bar; `non_blocking` never waits (questions are shown while the run keeps working — you may answer any of them); `none` never asks the council (open questions are recorded in the report). `--human` overrides; a run with no terminal on stdin takes `none` unless a posture is stated (and notes it) |
| `watchdog_sec` | `600` | How often the chair receives a digest of in-flight seats. `0` disables the watchdog |
| `planning_rounds` | `4` | implement: rounds the planner crew gets to converge on a direction |
| `fix_budget` | `3` | implement and fix: the repair ladder one stage or finding may spend before it is blocked |
| `replans` | `2` | implement and fix: the re-structures one stage or finding may spend before it is blocked |
| `planner` | (none) | implement: name of a `plan` council to convene as the run's planning crew |
| `reviewer` | (none) | implement and fix: name of a `review` council to convene as the run's per-stage or per-finding reviewer crew |
| `review` | (none) | fix: name of a `review` council to convene first, for the findings the run fixes |
| `commit` | `true` | fix: whether a passed finding lands as the run's own commit; `false` leaves the fixes in the tree |
| `chair_timeout_sec` | `300` | Bound on one of the chair's passes |
| `sandbox_mib` | `32768` | tmpfs shared by all member upper layers. Ignored in place |
| `in_place` | `false` | Run members in the real project (no namespaces, no overlays, no write journal). `--in-place` forces it on; an implement or fix run is always in place |
| `verbosity` | `quiet` | What the run directory keeps: `quiet` the report and per-member stderr, `summary` adds `run.json`, `detail` adds `human_input.json` and (plan runs) the deliberation `report.md` (always kept when no direction shipped), `debug` adds `events.jsonl`, `full` adds the verbatim protocol streams in `agents/`. `--verbosity` overrides |
| `pi_cli` | discovered | Path or name of the pi CLI (probed with `--version`) |

Seats (and the chair) also take `provider` and `model` (a `provider` without a `model` is refused — pi won't start a seat configured that way) and `persona`. An unknown model warns (rather than fails the run). An implement or fix builder seat additionally takes `role`: `code`, `prose` or `both` (default) — `prose` seats are handed prose stages only; a fix run's baton goes to a non-prose builder.

### `max_concurrency` per provider

`[providers.<name>]` caps a provider: `max_concurrency = N` is the total number of requests the provider takes at once (the chair's included — the chair keeps its own slot, so a provider that takes N runs the seats at N−1 when the chair sits on it). `max_concurrency = "auto"` reads the number the provider reports (the orchestrator takes the provider's endpoint from pi's `models.json`, reads the limit it serves (`max_num_seqs` on a radiance server); `mech-council doctor` checks without convening). A provider with no `[providers]` entry is uncapped: every seat on it may be in flight at once (the provider queues the rest). A seat that names no provider (pi's default) is neither capped nor probeable — name the provider on the seat to cap it. When `auto` reads no limit, the provider runs uncapped and the run notes it.

### `implement`: plan, build, review, in place

`mode = "implement"` is a build, not a review: it ends with a changed tree and an `implementation.md` report; it never commits (you review the whole diff when the run is done). It always runs in place (it edits the real project) and refuses a dirty git tree unless you pass `--dirty` (the stage diffs and the report's diffstat are then measured against the tree as the run starts — clean or dirty; a project that is not a git repo still runs, with a weaker diff and a note).

An implement council has a chair and builder seats, plus at most two borrowed councils: `planner` is a `plan` council that convenes first (delivering the direction) and `reviewer` a `review` council whose crew reviews every stage before it passes. Borrowed crews keep their own rosters, chairs and personas but inherit the run's knobs; their seats join the one roster with crew-suffixed names (`Metic (planner)`, `Metic (reviewer)` — builders keep their own, `Forge`). The run's plan comes from a `planner` crew that convenes or a `--plan` document the run's chair structures (a run with neither is refused; with either, a single builder may build).

`--plan <file>` skips the planning phase: the run's chair structures the document into gated stages, and the run goes straight to building. A stage is a final state and a **gate** (the check that proves it: a command or a statement of what must be true). At every review the review crew runs and verifies the gate (the run never runs it itself — a gate that is prose still works). A stage passes when the crew's verdict is pass and it has nothing left to report (it re-reports what it still finds: a finding outlives the passes until it is fixed or withdrawn — a `trivial` nit is the exception: past the builder's second pass it stops holding the stage open and stays on the docket and in the report). When the crew's verdicts do not read, the run's chair verifies the gate itself. A stage that names no gate has nothing to verify: it passes when the review crew has nothing left to report. New text a stage needs (docs, release notes) is implemented in the same stage (the builder writes it and names it as `user_text`); the report prints it. A `prose`-role stage (whose entire artifact is user-visible text) is handed only to the seats that can take prose.

The repair ladders are finite, so the build half always ends: a failed gate sends the stage's findings to the builder as a fix pass (`fix_budget`); when nothing works, the stage is replanned smaller (`replans`); an unreadable builder reply spends a rung the same way. Past both ladders the stage is **blocked** (the run continues over the rest of the plan, ending `partial` with what landed, where it stopped and why). Seats may message each other during the build (`say_to` takes a seat ID; the roster each prompt carries is how a seat learns them). The run's chair is on hand for structure, splits and stuck seats, and (with `human = "blocking"`) a blocked stage asks you whether to carry on or hold. The approval prints the adopted plan (every stage's final state and the gate that will be checked), so a `proceed` agrees to a plan, not a yes/no. The run's two calls of its own (the approval before the first edit and the carry-on-or-hold on a blocked stage) take only an explicit selection — the option's number or its words: the run reads one bit from each call, and a qualifier in your own words is not a decision. An approval that doesn't pick `proceed` is a hold; a blocked stage carries on unless the answer says `hold`.

```sh
mech-council build                     # (plan phase, when a planner is named), adopt plan, build, review, report
mech-council build --plan docs/PLAN.md # skip the planners; structure the plan document instead
```

### `fix`: find, fix, commit — one finding at a time

`mode = "fix"` is a build off a review: the `review` crew finds the defects and the builder seat fixes what the gate selected, one finding at a time (the agreed findings in severity order, then the ones the gate adds). It always runs in place and **commits**: a finding that passes its verify lands as the run's own commit (`mech-council`, the run's identity — you rework the history later); a finding that fails burns its ladder then rolls back to its pre-finding tree (the failed fix's diff saved to the run directory as `finding-NN.diff`). A commit the project's hooks refuse aborts the run on that finding (its changes left in the tree, the repo's index back as the run found it); when the hook says nothing, the reason names the likely causes. The commit is the safety model: a project that is not a git repo is refused; a dirty tree is refused unless you pass `--dirty` (and with it the run's commits may sweep in what was already dirty); `commit = false` lands the fixes in the tree without committing.

A fix council has a chair and builder seats, plus at most two borrowed councils: `review` (a `review` council convened first to find the defects) and `reviewer` (a `review` crew that verifies each fix; with no `reviewer` named, the `review` crew verifies). The fix council's `goal`, when stated, is the review crew's goal: it steers the hunt. Without one the review crew keeps its own goal and the builder takes its how from its persona. Findings come from the `review` council — or from `--review-file <report.json>` when passed (superseding the configured council): the machine-readable report of a previous review run (whose agreed findings are the list, as-is). A curated file is the curation: a file run has no review crew and no gate.

In a council run the findings pass a **gate** before the fixes begin: one question per finding (fix or skip) — agreed findings default to fixing, the rest to skipping (and a disputed finding may be added only here). `human = "none"` takes the defaults without asking; `blocking` waits (a closed stdin declines what is left, the defaults take it — that is the overnight run's "no human"); `non_blocking` shows the gate and does not wait.

Each finding is planned alone (one plan, one gate, the smallest change the finding allows) and built; the verifying crew re-runs the gate and reviews the diff before the finding passes — the builder gets the same finite repair ladder as implement (`fix_budget` fix passes, then `replans`) when it does not. A finding past both ladders is **blocked** (the tree rolls back to the finding's pre-state; the run keeps going and ends `partial`; `fixed` when every selected finding landed and the final check passed). With a verifying crew on hand, a final check over the whole project closes the run; `fix.md` reports the gate, the finding ledger, what landed and the final check.

```sh
mech-council fixit                           # review, gate, then fix and commit the agreed findings
mech-council fixit --review-file report.json # fix a previous run's findings, ungated
```

### `extends`: one roster, several councils

A council that only wants a different goal says `extends` and inherits another's seats and chair:

```toml
[councils.review]                   # a goal, three seats and a chair
mode = "review"
goal = "See if there is anything here that should be fixed or improved."

[[councils.review.agents]]
name = "Metic"
persona = "You hunt correctness bugs."

[[councils.review.agents]]
name = "Senior"
persona = "Smallest change that satisfies the goal."

[[councils.review.agents]]
name = "Coworker"
persona = "You inherit this in eighteen months."

[councils.review.chair]
name = "Chair"

[councils.review-staged]            # same council, narrower scope (three lines)
extends = "review"
goal = "Another agent staged these changes; did they do a good job?"

[councils.review-quick]             # … or same council, smaller bench
extends = "review"
goal = "The defects you would fix today."
max_rounds = 3

[[councils.review-quick.agents]]
name = "Senior"
drop = true                         # retire an inherited seat

[[councils.review-quick.agents]]
name = "Metic"
persona = "One line per finding."   # patch one key (seat keeps everything else)

[councils.review-quick.chair]
persona = "Be conservative: merge only the same defect." # the chair merges key by key
```

`[[agents]]` entries match inherited seats **by name** (a stated key replaces that key; an unmatched name joins the end of the roster; `drop = true` retires a seat — a council still needs at least two after the drops). `[chair]` merges key by key.

A council whose name starts with `_` is a template: `extends` reaches it, `mech-council <name>` does not, and it may be a partial council (a roster with no chair, or a few knobs to pull into several councils).

## The sandbox

Each member sees your project through an overlay: the project is the read-only lower layer; the member's own writes land in an upper layer in a tmpfs that is discarded; the member's `$TMPDIR` is scratch space that never enters the write journal. The member's run directory is masked, and `/proc` closes the run's own file objects to the member (reading the run's `cwd`, `environ` or `exe` or listing its `fd` answers `EACCES`). The clearing holds while the run is unprivileged: at uid 0 or with `CAP_SYS_PTRACE`, a seat can list the run's open descriptors (the run notes this when it runs at uid 0). When the run ends, it sweeps every namespace it created (including tool shells that detached into their own process group); survivors are named in `run.json` when any remain (`summary` verbosity or higher; the console says so either way).

The sandbox keeps members from stepping on each other and leaving writes in your project. It is not a security boundary (the overlay only covers the project; a seat reads the rest of the host filesystem as you do). The recommended setup is a container with only the directory you want reviewed mounted.

### In place

`--in-place` or `in_place = true` convenes the same council with nothing between the seats and the project. What changes:

- Every seat works in the **same real tree** (the briefings say a peer's half-finished edit is not a defect and not yours to finish)
- The **namespace sweep cannot run** (members share this namespace: only their own process groups are signalled, and a tool shell that moved to a process group of its own can outlive the run). `run.json` records `"namespace_sweep": "none (in place)"` (`summary` verbosity or higher)
