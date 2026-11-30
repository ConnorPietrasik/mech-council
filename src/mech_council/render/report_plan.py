from __future__ import annotations

from ..deliberation.dispositions import derive
from ..deliberation.escalations import HELD_BACK, MOOT, NO_HUMAN, NOT_WAITED, SETTLED, UNBACKED, effective_class, held_back
from ..deliberation.notes import item_notes, report_notes, standing_corrections
from ..deliberation.state import (
    ANSWERED,
    ASKED,
    NO_PREFERENCE,
    REJECTED,
    RETRACTED,
    SKIPPED,
    WITHDRAWN,
    Docket,
    Note,
    Question,
)
from .context import ReportContext
from .doc import Block, Group, Heading, List, ListItem, Paragraph, Part, Report, T, Text
from .markdown import render_md
from .text import caption

RULES: tuple[ListItem, ...] = (
    ListItem(T("A ", ("prescriptive", "bold"), ' line ("do X") is a settled outcome: follow it.')),
    ListItem(T("A ", ("descriptive", "bold"), ' line ("the code does X") is a claim about the tree: the code wins.')),
    ListItem(T("An outcome you cannot actually produce is surfaced, never silently followed.")),
    ListItem(T("Meet each stage's validation gate before starting the next one.")),
)


def build(docket: Docket, context: ReportContext, *, run_dir: str = "", converged: str | None = None, record_name: str = "") -> Report:
    """The agreed surface: what an implementer or a `--plan` chair acts on, without the deliberation."""
    blocks: list[Block] = context.interrupted_blocks()
    blocks += [Heading(2, T("Rules for the implementer")), List(RULES)]
    blocks += [Heading(2, T("Roster")), context.roster_table(extra="backing")]
    blocks += _chosen(docket, context, converged)
    blocks += _stages(docket, context, converged)
    blocks += _assumptions(docket, context)
    blocks += _agreed_points(docket, context)
    blocks += _decision_index(docket, context)
    blocks += folded_ids(docket)
    blocks += _record_pointer(context, record_name)
    blocks += context.artifacts(run_dir)
    return Report(title=T("Implementation plan"), outcome=context.outcome, meta=context.meta(), blocks=tuple(blocks))


def build_record(docket: Docket, context: ReportContext, *, run_dir: str = "", converged: str | None = None) -> Report:
    """The full deliberation record behind the plan: what the surface summarizes."""
    blocks: list[Block] = context.interrupted_blocks()
    blocks += [Heading(2, T("Roster")), context.roster_table(extra="backing")]
    blocks += _record_direction(docket, context, converged)
    blocks += _decision_points(docket, context)
    blocks += folded_ids(docket)
    blocks += _human_input(docket, context)
    blocks += _notes(docket, context, under=set(docket.items))
    blocks += _qa(docket, context)
    blocks += _alternatives(docket, context)
    blocks += _rounds(docket, context)
    blocks += context.artifacts(run_dir, record=True)
    return Report(title=T("The deliberation record"), outcome=context.outcome, meta=context.meta(), blocks=tuple(blocks))


def render(docket: Docket, context: ReportContext, *, run_dir: str = "", converged: str | None = None) -> str:
    return render_md(build(docket, context, run_dir=run_dir, converged=converged))


def render_record(docket: Docket, context: ReportContext, *, run_dir: str = "", converged: str | None = None) -> str:
    return render_md(build_record(docket, context, run_dir=run_dir, converged=converged))


def _majority_cut(context: ReportContext) -> str:
    """An interrupted run's verdict on a direction that never fully settled."""
    cut = context.interrupted
    return f"{cut.name} ended the run with this direction holding the majority, not settled" if cut is not None else ""


def _chosen(docket: Docket, context: ReportContext, converged: str | None) -> list[Block]:
    blocks: list[Block] = [Heading(2, T("Chosen direction"))]
    if not converged:
        blocks.append(Paragraph(T("The council did not settle a direction. The candidates, side by side:")))
        items: list[ListItem] = []
        for token in docket.directions():
            backers = [a for a in docket.roster if docket.direction_origin(a) == token]
            items.append(ListItem(T((token, "code"), f" — backed by {_names(backers, context)}")))
        shrug = [a for a in docket.roster if docket.backing.get(a) == NO_PREFERENCE]
        if shrug:
            items.append(ListItem(T(("no_preference", "code"), f" — {_names(shrug, context)}")))
        never = [a for a in docket.roster if not docket.backing.get(a)]
        if never:
            items.append(ListItem(T(("declined", "code"), f" — {_names(never, context)}")))
        ask = docket.direction_ask()
        if ask is not None:
            if docket.human == "none":
                sub = (ListItem(T(f"answer: {ask.answer}")),) if ask.answer else ()
                items.append(
                    ListItem(T(f"the council's split was recorded, with no human on the run to choose ({ask.id}): ", ask.text), sub=sub)
                )
            else:
                sub = (
                    ListItem(T(f"answer: {ask.answer}"))
                    if ask.answer
                    else ListItem(T(f"{'declined' if ask.state == SKIPPED else 'never answered'}")),
                )
                items.append(ListItem(T(f"the human was asked ({ask.id}): ", ask.text), sub=sub))
        blocks.append(List(tuple(items)))
        blocks.append(Paragraph(T("No direction is printed for you to follow: nobody chose one.")))
        return blocks
    artifact, note = resolve_direction(docket, converged)
    token_items: list[ListItem] = [ListItem(T("converged token: ", (converged, "code")))]
    if cut := _majority_cut(context):
        token_items.append(ListItem(T((cut, "bold"))))
    if note:
        token_items.append(ListItem(T((note, "bold"))))
    blocks.append(List(tuple(token_items)))
    if artifact is None:
        blocks.append(Paragraph(T("(no plan artifact behind that token)")))
        return blocks
    tail: list[Block] = [Paragraph(T(f"The plan to build: {artifact.get('name') or converged}"))]
    if artifact.get("text"):
        tail.append(Paragraph(T(artifact["text"]), wrapped=True))
    blocks.append(Group(tuple(tail)))
    return blocks


def _record_direction(docket: Docket, context: ReportContext, converged: str | None) -> list[Block]:
    """The direction's verdict: the record says what won, the surface says what to build."""
    blocks: list[Block] = [Heading(2, T("Chosen direction"))]
    if not converged:
        blocks.append(Paragraph(T("The council did not settle a direction.")))
        return blocks
    _, note = resolve_direction(docket, converged)
    items = [ListItem(T("converged token: ", (converged, "code")))]
    if cut := _majority_cut(context):
        items.append(ListItem(T((cut, "bold"))))
    if note:
        items.append(ListItem(T((note, "bold"))))
    blocks.append(List(tuple(items)))
    return blocks


def resolve_direction(docket: Docket, token: str) -> tuple[dict | None, str]:
    approach = docket.approaches.get(token)
    if approach is not None:
        return approach.artifact(), ""
    best = _fullest_backer(docket, token)
    return (best[1], "the named seat stated no plan") if best else (None, "no such plan")


def _fullest_backer(docket: Docket, token: str):
    best = None
    for agent in docket.roster:
        if docket.direction_origin(agent) != token:
            continue
        approach = docket.approaches.get(agent)
        if approach is None:
            continue
        artifact = approach.artifact()
        stages = len(artifact.get("stages") or [])
        if best is None or stages > best[2]:
            best = (agent, artifact, stages)
    return (best[0], best[1]) if best else None


def _stages(docket: Docket, context: ReportContext, converged: str | None) -> list[Block]:
    artifact, _ = resolve_direction(docket, converged) if converged else (None, "")
    blocks: list[Block] = [Heading(2, T("Stages"))]
    if not artifact or not artifact.get("stages"):
        return blocks + [Paragraph(T("No stages were settled."))]
    stage_blocks: list[Block] = []
    for index, stage in enumerate(artifact["stages"], 1):
        stage_blocks.append(Heading(3, T(f"Stage {index}: {stage.get('state') or '(unnamed)'}")))
        out: list[ListItem] = []
        if stage.get("gate"):
            out.append(ListItem(T("gate: ", stage["gate"])))
        if stage.get("scope"):
            out.append(ListItem(T("scope: ", stage["scope"])))
        for exception in stage.get("exceptions") or []:
            out.append(ListItem(T("exception: ", exception)))
        if out:
            stage_blocks.append(List(tuple(out)))
    blocks.append(Group(tuple(stage_blocks)))
    return blocks


def _assumptions(docket: Docket, context: ReportContext) -> list[Block]:
    blocks: list[Block] = [Heading(2, T("Assumptions"))]
    questions = [docket.questions[i] for i in docket.question_order if _touches_direction(docket, docket.questions[i])]
    if not questions:
        return blocks + [Paragraph(T("None the council had to make: every open question was answered."))]
    items: list[ListItem] = []
    for question in questions:
        kind = _assumption_kind(docket, question)
        class_ = effective_class(docket, question) if docket.human == "blocking" and question.state == ASKED else ""
        class_ = f", {class_}" if class_ and class_ != kind else ""
        owed = question.state == ASKED and effective_class(docket, question) == "blocking"
        tail = (
            "the run ended owing this: nothing was assumed in its place"
            if owed
            else f"assumed: {question.answer or 'whatever the seats did in its place'}"
        )
        items.append(
            ListItem(
                T((kind, "bold"), f" ({question.id}{class_}): ", question.text),
                tail=T(tail),
            )
        )
    blocks.append(List(tuple(items)))
    return blocks


def _assumption_kind(docket: Docket, question: Question) -> str:
    """Why this ask became an assumption, as the docket phrases it."""
    held = held_back(docket, question) if question.state == ASKED else next((m for m in question.markers if m in HELD_BACK), "")
    if NO_HUMAN in question.markers:
        return "no human on this run"
    if "unasked" in question.markers:
        return "unasked"
    if "unanswered" in question.markers:
        return "unanswered"
    if held:
        return held
    if question.state == SKIPPED:
        return "skipped"
    if any(e.undefended for e in _escalations(docket, question)):
        return "undefended"
    return "standing" if effective_class(docket, question) == "blocking" else "deferred"


def _agreed_points(docket: Docket, context: ReportContext) -> list[Block]:
    blocks: list[Block] = [Heading(2, T("Agreed points"))]
    if not docket.agreed_points:
        return blocks + [Paragraph(T("The chair's comparison recorded none."))]
    items: list[ListItem] = []
    for point in docket.agreed_points:
        who = _names(point.get("agents") or [], context)
        tail = f" — {who}" if who != "(nobody)" else " — the chair named no seats"
        items.append(ListItem(T(f"{point.get('point')}", tail)))
    blocks.append(List(tuple(items)))
    return blocks


def _decision_index(docket: Docket, context: ReportContext) -> list[Block]:
    """One line a point: what it settled to, and who raised it. The debate is the record's.

    Standing corrections print under their line: the surface must not point at a note it does not
    carry. The heading must stay out of RECORD_HEADINGS: a re-read plan is cut at the first record
    heading.
    """
    blocks: list[Block] = [Heading(2, T(f"Decision index ({len(docket.order)})"))]
    if not docket.order:
        return blocks + [Paragraph(T("None were raised."))]
    items: list[ListItem] = []
    for item in docket.items.values():
        state = item.disposition if item.closed else derive(docket, item.id)
        tail = f" — raised by {_names(item.raised_by, context)}"
        if item.closed:
            tail += f", closed round {item.closed_round}"
        corrections = tuple(note_line(docket.human_notes[nid], context) for nid in standing_corrections(docket, item.id))
        items.append(
            ListItem(T(f"{item.id} ", (f"[{state}]", "code"), f" {item.claim}", correction_tag(docket, item.id), tail), sub=corrections)
        )
    blocks.append(List(tuple(items)))
    return blocks


def _record_pointer(context: ReportContext, record_name: str) -> list[Block]:
    if not record_name:
        return []
    return [
        Paragraph(
            T(
                "The plan is the settled surface. The full deliberation is in ",
                (record_name, "code"),
                " — the direction's verdict, each point's debate and stances, the human input, the notes, the Q&A and the round verdicts.",
            )
        )
    ]


def _decision_points(docket: Docket, context: ReportContext) -> list[Block]:
    blocks: list[Block] = [Heading(2, T(f"Decision points ({len(docket.order)})"))]
    if not docket.order:
        return blocks + [Paragraph(T("None were raised."))]
    for item in docket.items.values():
        state = item.disposition if item.closed else derive(docket, item.id)
        group: list[Block] = [Heading(3, T(f"{item.id} ", (f"[{state}]", "code"), f" {item.claim}", correction_tag(docket, item.id)))]
        before: list[ListItem] = []
        if item.closed:
            before.append(ListItem(T(f"closed {item.disposition} in round {item.closed_round}")))
        before.append(
            ListItem(
                T(
                    "raised by: ",
                    _names(item.raised_by, context),
                    *([T(f" (also reported by {_names(item.also_reported_by, context)})")] if item.also_reported_by else []),
                )
            )
        )
        group.append(List(tuple(before)))
        if item.detail.strip():  # an empty detail must not print a stray line
            group.append(Paragraph(T(item.detail), wrapped=True))
        after: list[ListItem] = []
        for agent in docket.roster:
            record = docket.stance(item.id, agent)
            if record is None:
                continue
            tag = T(" ", ("declined", "code")) if record.declined else T()
            who = f"{caption(agent, context.captions)}: {record.stance} (round {record.round})"
            after.append(ListItem(T(who, tag, *([T(f" — {record.note}")] if record.note else []))))
        if item.parked_default and item.id in context.parked:
            after.append(ListItem(T("council default (no human on this run): ", item.parked_default)))
            if item.parked_assumption:
                after.append(ListItem(T("assumption: ", item.parked_assumption)))
        for note in item.history:
            after.append(ListItem(T("history: ", note)))
        for item_note in item_notes(docket, item.id):
            after.append(note_line(item_note, context))
        if after:
            group.append(List(tuple(after)))
        blocks.append(Group(tuple(group)))
    return blocks


def folded_ids(docket: Docket) -> list[Block]:
    """The ids the chair folded away: what a stale reference in the record means now."""
    if not docket.item_aliases:
        return []
    items = tuple(ListItem(T(f"{old} → {docket.resolve_item(new)}")) for old, new in docket.item_aliases.items())
    return [Heading(2, T(f"Folded ids — name the survivor, not the folded one ({len(docket.item_aliases)})")), List(items)]


def _human_input(docket: Docket, context: ReportContext) -> list[Block]:
    questions = [docket.questions[i] for i in docket.question_order]
    blocks: list[Block] = [Heading(2, T("Human input"))]
    if not questions:
        return blocks + [Paragraph(T("None was asked for."))]
    items: list[ListItem] = []
    for question in questions:
        if question.state == ASKED and NO_HUMAN in question.markers:
            # a no-human run never put the ask in front of anyone: "standing" would say the run is waiting
            state = "never asked"
        elif question.state == ASKED and NOT_WAITED in question.markers:
            # the run's own gate on a run that never waits: "standing" would say the run is waiting
            state = "not waited on"
        elif question.state == ASKED and UNBACKED in question.markers:
            # the council itself kept the ask back: "standing" would say the run is waiting on it
            state = "unseconded"
        elif question.state == ASKED and SETTLED in question.markers:
            state = "settled"
        elif MOOT in question.markers and not question.answer:
            # its item settled under it: the run owed nothing here and assumed nothing
            state = "moot"
        elif question.state != ASKED:
            state = question.state
        elif "unanswered" in question.markers:
            state = "unanswered"
        elif "unasked" in question.markers:
            state = "unasked"
        else:
            # open and unmarked: standing is the run-that-waits word; a run that never waits defers it
            state = "standing" if effective_class(docket, question) == "blocking" else "deferred"
        subs: list[ListItem] = []
        for seat, said in question.also_asked.items():
            subs.append(ListItem(T(f"asked as well by {_names([seat], context)}: ", said)))
        if question.retracted_by:
            subs.append(ListItem(T(f"retracted by {_names([question.retracted_by], context)} in round {question.retracted_round}")))
        if question.merged_into:
            subs.append(ListItem(T(f"folded into {question.merged_into}: the same ask in other words")))
        for seat, answer in question.peer_answers.items():
            said = "answered it and asks it still" if seat in question.askers else "answered instead of asking"
            subs.append(ListItem(T(f"{said}: ", _names([seat], context), f": {answer}")))
        if question.answer:
            subs.append(ListItem(T(f"authoritative answer (round {question.answer_round}): ", question.answer)))
        elif question.moot_with:
            subs.append(ListItem(T(f"moot with {question.moot_with}: the council settled that item, so nothing was assumed in its place")))
        elif MOOT in question.markers:
            subs.append(ListItem(T("the council settled its item, so nothing was assumed in its place")))
        elif NO_HUMAN in question.markers:
            subs.append(ListItem(T("raised, but this run had no human to answer it")))
        elif NOT_WAITED in question.markers:
            subs.append(ListItem(T("the run recorded it and kept going; it never waited on this one")))
        elif UNBACKED in question.markers:
            subs.append(ListItem(T("no second seat backed it: the council never put this to you — it is a result, not a question you owe")))
        elif SETTLED in question.markers:
            subs.append(ListItem(T("a seat answered it: the council took that answer as settlement, so this was never put to you")))
        elif question.state == ASKED and effective_class(docket, question) == "blocking":
            subs.append(ListItem(T("the run ended owing this: nothing was assumed in its place")))
        else:
            subs.append(ListItem(T("assumed in its place: whatever the council did with it — never settled")))
        # a fold empties askers onto the survivor; raised_by keeps the folded id's own origin
        who = _names(question.askers or question.raised_by, context)
        items.append(ListItem(T(f"{question.id} ({state}) ", who, f": {question.text}"), sub=tuple(subs)))
    blocks.append(List(tuple(items)))
    return blocks


def _notes(docket: Docket, context: ReportContext, *, under: set[str]) -> list[Block]:
    """The ledger minus the notes that print under their item in this report."""
    notes = report_notes(docket)
    filed = {note.id for note in notes if note.item_id in under}
    flat = [note for note in notes if note.id not in filed]
    blocks: list[Block] = [Heading(2, T(f"Notes for the human ({len(flat)})"))]
    if filed:
        blocks.append(Paragraph(T(f"Notes about an item print with it — {len(filed)} filed.")))
    if not flat:
        if not filed:
            blocks.append(Paragraph(T("Nothing was said to you that needed no answer.")))
        return blocks
    items: list[ListItem] = []
    for note in flat:
        where = f" (on {note.item_id})" if note.item_id else ""
        state = "retracted" if note.state == RETRACTED else "standing"
        shown = f"shown to you in round {note.shown_round}" if note.shown_round is not None else "report only: no checkpoint showed it"
        subs: list[ListItem] = [ListItem(T(shown))]
        if note.state == RETRACTED:
            reason = f": {note.retract_reason}" if note.retract_reason else ""
            after = ", after you had been shown it" if note.shown_round is not None else ""
            subs.append(ListItem(T((f"retracted in round {note.retracted_round}", "bold"), after, reason)))
        items.append(ListItem(T(f"{note.id} ({state}){where} ", _names([note.by], context), f": {note.text}"), sub=tuple(subs)))
    blocks.append(List(tuple(items)))
    return blocks


def correction_tag(docket: Docket, item_id: str) -> Text:
    """A standing correction supersedes the item's own text, so the item's heading points at it."""
    ids = standing_corrections(docket, item_id)
    if not ids:
        return T()
    shown = ", ".join(ids[:3]) + (f", +{len(ids) - 3} more" if len(ids) > 3 else "")
    return T("  ", (f"[corrected: {shown}]", "code"))


def note_line(note: Note, context: ReportContext) -> ListItem:
    """A note filed under an item: the one line the item's section prints for it."""
    who = _names([note.by], context)
    label = f"correction, {who}" if note.kind == "correction" else who
    if note.also_noted_by:
        label += f", also noted by {_names(note.also_noted_by, context)}"
    parts: list[Part] = ["note: ", (note.id, "bold"), f" ({label}"]
    if note.state == RETRACTED:
        reason = f": {note.retract_reason}" if note.retract_reason else ""
        parts.append(f", retracted in round {note.retracted_round}{reason}")
    parts.append(f"): {note.text}")
    if note.shown_round is None:
        parts.append(" (report only: no checkpoint showed it)")
    return ListItem(T(*parts))


def _qa(docket: Docket, context: ReportContext) -> list[Block]:
    blocks: list[Block] = [Heading(2, T("Planner Q&A"))]
    if not docket.qa_order:
        return blocks + [Paragraph(T("None asked."))]
    items: list[ListItem] = []
    for qid in docket.qa_order:
        qa = docket.qa[qid]
        sub = (ListItem(T(f"answer: {qa.answer}")),) if qa.answer else ()
        items.append(ListItem(T(f"{qa.id} {_names([qa.asker], context)} → {_names([qa.to], context)}: {qa.text}"), sub=sub))
    blocks.append(List(tuple(items)))
    return blocks


def _alternatives(docket: Docket, context: ReportContext) -> list[Block]:
    blocks: list[Block] = [Heading(2, T("Alternatives on the table"))]
    if not docket.approaches:
        return blocks + [Paragraph(T("No plans were put on the table."))]
    items: list[ListItem] = []
    for agent in docket.roster:
        approach = docket.approaches.get(agent)
        if approach is None:
            continue
        original = approach.original or "(no text)"
        subs: list[ListItem] = [ListItem(T(stage.get("state", ""))) for stage in approach.stages]
        subs += [ListItem(T("rejected: ", alternative)) for alternative in approach.rejected_alternatives]
        subs += [
            ListItem(
                T(
                    "revision ",
                    (str(revision.get("name") or "?"), "code"),
                    f" (round {revision.get('round')}): {len(revision.get('stages') or [])} stages",
                )
            )
            for revision in approach.revisions
        ]
        items.append(ListItem(T(f"{caption(agent, context.captions)}: ", original.splitlines()[0] if original else ""), sub=tuple(subs)))
    blocks.append(List(tuple(items)))
    return blocks


def _rounds(docket: Docket, context: ReportContext) -> list[Block]:
    blocks: list[Block] = [Heading(2, T("Round-by-round verdicts"))]
    for record in docket.rounds:
        group: list[Block] = [Heading(3, T(f"Round {record.round}"))]
        if record.summary:
            group.append(Paragraph(T(record.summary)))
        group.append(List(tuple(ListItem(T(f"{caption(agent, context.captions)}: {line}")) for agent, line in record.lines)))
        blocks.append(Group(tuple(group)))
    return blocks


def _touches_direction(docket: Docket, question: Question) -> bool:
    if question.direction_ask:
        return False  # the split itself, printed under "Chosen direction", never one of the plan's assumptions
    if question.state in (ANSWERED, WITHDRAWN):
        return False
    if question.item_id is None:
        return True
    item = docket.items.get(question.item_id)
    return item is None or item.disposition != REJECTED


def _escalations(docket: Docket, question: Question):
    return [e for e in docket.escalations.values() if e.question_id == question.id]


def _names(ids: list[str], context: ReportContext) -> str:
    return ", ".join(caption(i, context.captions) for i in ids) or "(nobody)"
