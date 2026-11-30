from __future__ import annotations

from ..deliberation.dispositions import DISPUTE_ROUNDS, MAX_REOPENS, derive
from ..deliberation.escalations import MOOT, SETTLED, UNBACKED, effective_class, held_back, showable, stop_holders
from ..deliberation.notes import folded_away
from ..deliberation.state import ANSWERED, ASKED, DISPUTED, NO_PREFERENCE, SPLIT, STANDING, Docket, Question
from ..modes.base import adapter_for


def render(docket: Docket, viewer: str, *, extra_sections: list[tuple[str, str]] | None = None) -> str:
    adapter = adapter_for(docket.mode)
    noun = adapter.item_noun_plural
    out: list[str] = [f"Docket for {viewer} — round {docket.round}"]
    if docket.human == "non_blocking":
        out.append("the run never waits on the council's questions")
    elif docket.human == "none":
        out.append("no human on this run: the asks are the report's, not a checkpoint's")
    out.append("")

    for title, body in extra_sections or []:
        out += [f"## {title}", body, ""]

    open_items = docket.open_items()
    out.append(f"## Open {noun} ({len(open_items)})")
    if not open_items:
        out.append("(none)")
    for item in open_items:
        state = derive(docket, item.id)
        yours = " [yours]" if viewer in item.raised_by or viewer in item.also_reported_by else ""
        out.append(f"### {item.id} [{state}]{yours} {item.claim}")
        if item.detail:
            out.append(f"    {item.detail}")
        if item.evidence:
            out.append(f"    evidence: {item.evidence}")
        out.append(f"    severity: {item.severity} · raised by {_who(item.raised_by, viewer)}")
        if state == DISPUTED:
            since = item.disputed_since or docket.round
            out.append(f"    the bar rules in round {since + DISPUTE_ROUNDS}: agreed if the bar is met, the split recorded if not")
        if item.also_reported_by:
            out.append(f"    also reported by {_who(item.also_reported_by, viewer)}")
        for agent in docket.roster:
            record = docket.stance(item.id, agent)
            if record is None:
                out.append(f"    {_who([agent], viewer)}: (no stance yet)")
                continue
            flags = []
            if record.declined:
                flags.append("declined")
            if agent == viewer:
                flags.append("yours")
            suffix = f" [{','.join(flags)}]" if flags else ""
            line = f"    {_who([agent], viewer)}: {record.stance} (round {record.round}){suffix}"
            if record.note:
                line += f" — {record.note}"
            if record.evidence:
                line += f" | evidence: {record.evidence}"
            out.append(line)
        for escalation in docket.standing_escalations(item.id):
            question = docket.questions.get(escalation.question_id)
            if question is None:
                continue
            suffix = (
                f" ({'effective-blocking' if effective_class(docket, question) == 'blocking' else 'deferred'})"
                if docket.human == "blocking" and question.state == ASKED
                else ""
            )
            out.append(f"    needs_human from {_who([escalation.asker], viewer)}: {question.text}{suffix}")
        out.append("")

    closed = docket.closed_items()
    if closed:
        out.append(
            f"## Settled {noun} — a challenge is a fresh stance with new evidence; each item takes {MAX_REOPENS} challenges, "
            f"then the closure stands ({len(closed)})"
        )
        for item in closed:
            out.append(f"- {item.id} [{item.disposition}, round {item.closed_round}] {item.claim}")
            if item.disposition == SPLIT:
                out.append("  - terminal: the recorded split stands, no challenge reopens it")
            for entry in item.history:
                out.append(f"  - {entry}")
        out.append("")

    if docket.item_aliases:
        out.append(f"## Folded {noun} — name the survivor, not the folded id ({len(docket.item_aliases)})")
        for old, new in docket.item_aliases.items():
            out.append(f"- {old} → {docket.resolve_item(new)}")
        out.append("")

    shown_asks, weighing, answered_asks = _ask_sections(docket)
    if shown_asks:
        shown_title = "Questions the council raised" if docket.human == "none" else "Questions for the human"
        out.append(f"## {shown_title} ({len(shown_asks)})")
        for question in shown_asks:
            out.append(_question_line(docket, question, viewer))
        out.append("")
    if weighing:
        out.append(f"## Asks not put to the human — second one, answer one, or retract your own ({len(weighing)})")
        for question in weighing:
            out.append(_question_line(docket, question, viewer))
        out.append("")
    if answered_asks:
        out.append(f"## Human answers — plan against these, never your own guess ({len(answered_asks)})")
        for question in answered_asks:
            out.append(_question_line(docket, question, viewer))
        out.append("")

    notes = _notes_section(docket, viewer)
    if notes:
        out += notes
        out.append("")

    answered = [qid for qid in docket.qa_order if docket.qa[qid].answer]
    unanswered = [qid for qid in docket.qa_order if not docket.qa[qid].answer]
    if answered or unanswered:
        out.append("## Agent questions")
        for qid in unanswered + answered:
            qa = docket.qa[qid]
            out.append(f"- {qa.id} {_who([qa.asker], viewer)} → {_who([qa.to], viewer)}: {qa.text}")
            if qa.answer:
                out.append(f"  answer from {_who([qa.to], viewer)}: {qa.answer}")
        out.append("")

    if docket.mode == "plan":
        out += _plan_sections(docket, viewer)
    return "\n".join(out).rstrip() + "\n"


#: notes older than this wait in the report
NOTE_WINDOW = 2


def _notes_section(docket: Docket, viewer: str) -> list[str]:
    """What peers told the human without asking."""
    notes = (docket.human_notes[nid] for nid in docket.note_order)
    standing = [note for note in notes if note.state == STANDING and not folded_away(docket, note)]
    fresh = [note for note in standing if note.updated_round >= docket.round - NOTE_WINDOW]
    if not fresh:
        return []
    out = [f"## Notes for the human — nothing to answer ({len(fresh)})"]
    for note in fresh:
        where = f" (on {note.item_id})" if note.item_id else ""
        kind = " [correction]" if note.kind == "correction" else ""
        also = f" — also noted by {_who(note.also_noted_by, viewer)}" if note.also_noted_by else ""
        out.append(f"- {note.id}{where}{kind} {_who([note.by], viewer)}, round {note.round}: {note.text}{also}")
    if len(fresh) < len(standing):
        out.append(f"- +{len(standing) - len(fresh)} older note(s), in the report")
    if any(note.by == viewer for note in fresh):
        out.append('  retract one of yours that turns out wrong: `retract_note: ["N1"]` — the human may have read it')
    return out


def _question_line(docket: Docket, question: Question, viewer: str) -> str:
    where = f" (on {question.item_id})" if question.item_id else " (no item)"
    if question.state == ANSWERED:
        state = f"answered, round {question.answer_round}"
    elif docket.human == "blocking":
        state = effective_class(docket, question)
    else:
        state = question.state
    line = f"- {question.id}{where}, {state}: {question.text}"
    if question.askers:
        line += f"\n  asked by {_who(question.askers, viewer)}"
    for seat, said in question.also_asked.items():
        line += f"\n  asked as well by {_who([seat], viewer)}: {said}"
    if question.blocked_by:
        line += (
            f"\n  asked to stop the run for it: {_who(question.blocked_by, viewer)}"
            f" ({len(stop_holders(docket, question))}/{docket.bar()} at the bar)"
        )
    for seat, answer in question.peer_answers.items():
        said = "answered it and asks it still" if seat in question.askers else "answered instead of asking"
        line += f"\n  {said} — {_who([seat], viewer)}: {answer}"
    held = held_back(docket, question) if question.state == ASKED else ""
    if held == MOOT:
        line += f"\n  moot: {question.item_id} was settled while this stood — retract it, or ask over no item what the closure left open"
    elif held == SETTLED and viewer in question.raised_by:
        backed = ", and a second seat must back it" if len(question.askers) < 2 else " — a peer already backs it"
        line += f"\n  only you can call that answer not enough: `insist` on it if it misses something{backed}"
    elif held == SETTLED:
        line += f"\n  held back by that answer: only {_who(question.raised_by or question.askers[:1], viewer)} can call it not enough"
    elif held == UNBACKED and viewer in question.askers:
        line += "\n  no second seat: only a peer can `second` it — `retract` it if you no longer need the answer"
    elif held == UNBACKED:
        line += "\n  no second seat: it never reaches the human until you `second` it or answer it with `answer_question`"
    if question.state == ANSWERED and question.answer:
        line += f"\n  ANSWER (authoritative): {question.answer}"
    elif question.state == ASKED:
        if state == "blocking":
            line += "\n  unanswered and effective-blocking: do NOT guess. Say what you need and stop."
        else:
            line += "\n  unanswered and deferred: write it into your assumptions."
    if question.recommendation:
        line += f"\n  asker's recommendation: {question.recommendation}"
    return line


def _ask_sections(docket: Docket) -> tuple[list[Question], list[Question], list[Question]]:
    """The asks to show the human, the ones still open, and the answered ones."""
    from ..deliberation.termination import unsettled_questions

    open_asks = unsettled_questions(docket)
    answered = [q for q in (docket.questions[i] for i in docket.question_order) if q.state == ANSWERED and q.answer]
    return (
        [q for q in open_asks if showable(docket, q)],
        [q for q in open_asks if not showable(docket, q)],
        answered,
    )


def _plan_sections(docket: Docket, viewer: str) -> list[str]:
    out = ["## Approaches"]
    for agent in docket.roster:
        approach = docket.approaches.get(agent)
        if approach is None:
            continue
        artifact = approach.artifact()
        out.append(f"- {_who([agent], viewer)}: {artifact.get('name') or 'the original plan'}")
        for stage in artifact.get("stages") or []:
            out.append(f"  - {stage.get('state', '')}" + (f" (gate: {stage['gate']})" if stage.get("gate") else ""))
    out.append("")
    out += _backing_section(docket, viewer)
    return out


def _backing_section(docket: Docket, viewer: str) -> list[str]:
    if not docket.backing:
        return []
    out = ["## Backing now"]
    for agent in docket.roster:
        token = docket.backing.get(agent)
        shown = "no preference" if token == NO_PREFERENCE else (token or "(none yet)")
        out.append(f"- {_who([agent], viewer)}: {shown}")
    out.append("")
    return out


def _who(ids: list[str], viewer: str) -> str:
    return ", ".join("you" if i == viewer else i for i in ids) or "(nobody)"
