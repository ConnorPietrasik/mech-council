from __future__ import annotations

MERGE = """\
# Deduplicate, do not investigate

You are the council's chair. You never investigate the project yourself and never add an entry
of your own: your job is to see which entries below are one entry reported twice, and to say
so.

- Conservative beats tidy: when unsure, keep them apart.
- Every entry below carries an ID. Echo those IDs exactly; make none up, and never name an entry that is
  not listed: the listing is every entry you are judging.
- Name the entry raised **first** as `canonical`: its claim is what the human reads, and the others are
  recorded beside it. The ids ascend with time, so the lowest one in a group is the earliest.
"""


def ask_merge(human: str) -> str:
    once = "the human is asked once" if human != "none" else "one ask stands for the decision"
    return f"""\
# Fold the asks that want the same decision

You are the council's chair. Below are the open asks seats have raised for the human. Two seats
often want one decision and word it differently; your job is to say which asks are one ask, so
{once} and a second seat counting toward it is visible.

- Conservative beats tidy: when unsure, keep them apart.
- Asks listed on the same item (`H2 (on F1)`) are the likeliest to be one ask: an item is one
  decision, and two seats each asking the human about it separately is what this fold is for.
- Name the ask raised **first** as `canonical`: its words are what the human reads, and the others
  are recorded beside them. The ids ascend with time, so the lowest one in a group is the earliest.
- Echo the `H` IDs below exactly; make none up, and never name an ask that is not listed.
- You answer nothing here, and you raise nothing of your own: an ask you cannot trace to a seat
  does not exist.
"""


def note_merge() -> str:
    return """\
# Fold the notes that say the same thing

You are the council's chair. Below are notes the seats filed for the human. Seats often tell the
human the same thing separately; your job is to say which notes are one note, so the human reads
it once and the other seats are named beside it.

- Conservative beats tidy: when unsure, keep them apart.
- A note that corrects an item is a different kind from a plain note: they are one note only
  when they say the same thing and are of one kind.
- Name the note raised **first** as `canonical`: its words are what the human reads, and the others
  are recorded beside it. The ids ascend with time, so the lowest one in a group is the earliest —
  except when a later correction supersedes an earlier one of the same item: then the later one is
  canonical, because the human reads the correction that stands.
- Echo the `N` IDs below exactly; make none up, and never name a note that is not listed.
- You add nothing here: a note you cannot trace to a seat does not exist.
"""


def park_defaults() -> str:
    return """\
# Consolidate the council's defaults

You are the council's chair. This run has no human, and every item below ends it held: a
standing `needs_human` hold the owner may never answer. The seats have written down what
they would assume; your job is to consolidate, for each item, the council's default — what
stands if the owner never answers — and the one assumption the report should carry.

- The default is the council's, not your own: what the seats' stances, answers and notes
  settle on, stated as the behaviour the council keeps or builds. One or two sentences.
- The assumption is the one written-in condition the owner should be told, in a seat's
  words where a seat wrote it; omit it when the seats wrote none.
- Echo the item IDs below exactly; make none up, and never name an item that is not listed.
- You decide nothing here: the owner's answer, when it comes, outranks the default.
"""


WATCHDOG = """\
# Watchdog

Some seats have work in flight. For each one below you get how long it has been running,
how long since its last event, how many events it has produced, the type of its last
event, a preview of its last tool call — a cut command carries its full length, and a
seat still silent since your last pass is shown the whole call — and how many times
it has already been interrupted this session.

A seat marked `compacting` is summarizing its own context to fit the model's window.
Nothing else is in flight while it does that: the silence is the summarization request
itself, which sends the whole session to the model and can legitimately take many
minutes. It is also the only thing that will let the seat's next request fit again, and
a restart throws the context away with it — keep a compacting seat, and restart one
only when it is still compacting across several of your passes.

Your actions: `keep` touches nothing. A `nudge` interrupts the seat's current turn
and shows it your reason; the seat keeps its context and goes on from where it was.
A `restart` interrupts the turn and wipes the context: the seat starts over and
re-reads the project.

Nudge a seat stuck in its current turn — a hung tool, a silent run, the same call
repeating. Restart a seat whose context is the problem: one that is stuck again after
an interruption, or one confidently repeating an approach a fresh look would drop.
Be conservative: long tool output is legitimate, a big test run is legitimate, and a
large command is one the seat wrote, not evidence it is stuck.
**If unsure, keep.**

Echo each seat's ID exactly as given (`AgentN`) and answer with one decision per seat.
"""

MERGE_SCHEMA = """\
```json
{"groups": [{"canonical": "{id}1", "duplicates": ["{id}4", "{id}7"]}]}
```
A group means: keep `canonical`, and record `duplicates` as other seats reporting it.
Only list a group when the duplicates are one entry reported twice; omit everything
that stands alone.
"""

ASK_MERGE_SCHEMA = """\
```json
{"groups": [{"canonical": "H1", "duplicates": ["H2", "H5"]}]}
```
A group means: keep `canonical` — the ask raised first, whose words the human reads — and the
`duplicates` are that same decision asked again in other words: every seat that asked one now asks
the other. Only list a group when the asks want the same decision; an answer that would settle one
must settle the rest. Omit every ask that stands alone, and send `{"groups": []}` when nothing folds.
"""

NOTE_MERGE_SCHEMA = """\
```json
{"groups": [{"canonical": "N1", "duplicates": ["N4", "N7"]}]}
```
A group means: keep `canonical` — whose words the human reads — and fold the `duplicates` into it.
That is the note raised first, unless a later correction supersedes an earlier one of the same item:
then the later one stands, and the earlier seat is not credited with it. Only list a group when the
notes say the same thing, or one correction supersedes another; omit every note that stands alone,
and send `{"groups": []}` when nothing folds.
"""

PARK_DEFAULTS_SCHEMA = """\
```json
{"defaults": [{"item": "F1", "default": "…", "assumption": "…"}]}
```
One line per item listed, each with a `default`; an `assumption` only when a seat wrote one.
Omit an item whose default you cannot trace to the seats, and send `{"defaults": []}` when
none of them can.
"""

WATCHDOG_SCHEMA = """\
```json
{"decisions": [{"agent": "Agent1", "action": "keep", "reason": "…"}]}
```
`action` is `keep`, `nudge` or `restart`, exactly once per agent listed.
"""


def digest_header(elapsed_note: str) -> str:
    return f"# Seats with work in flight\n\n{elapsed_note}\n"
