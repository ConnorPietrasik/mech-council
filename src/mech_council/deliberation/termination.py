from __future__ import annotations

from .dispositions import derive
from .escalations import effective_class, held_back
from .state import (
    ASKED,
    CONSENSUS,
    CONVERGED_PARKED,
    DECLINED,
    DISPUTED,
    GO,
    HUMAN,
    NEEDS_OUTCOME,
    SKIPPED,
    STANDING,
    UNHEARD,
    UNSEEN,
    UNVETTED,
    Docket,
)


def unsettled_questions(docket: Docket) -> list:
    return [docket.questions[qid] for qid in docket.question_order if docket.questions[qid].state == ASKED]


def blocking_questions(docket: Docket) -> list:
    return [q for q in unsettled_questions(docket) if effective_class(docket, q) == "blocking"]


def held_back_questions(docket: Docket) -> list:
    """Unsettled asks the human will not be shown."""
    return [q for q in unsettled_questions(docket) if held_back(docket, q)]


def declined_blocking(docket: Docket) -> list:
    return [
        q for q in (docket.questions[i] for i in docket.question_order) if q.state == SKIPPED and effective_class(docket, q) == "blocking"
    ]


def parked_items(docket: Docket) -> list[str]:
    """The open items the council has parked: every one held by a standing needs_human escalation.
    Empty when any open item is still work — then the council has not parked."""
    open_ids = [i for i in docket.order if not docket.items[i].closed]
    if not open_ids or any(derive(docket, i) != HUMAN for i in open_ids):
        return []
    return open_ids


def park_reason(parked: list[str]) -> str:
    return f"; every open item is parked: {', '.join(parked)}"


def parked_seats(docket: Docket) -> list[str]:
    """Seats parked on a human decision: at least one standing needs_human hold. A parked seat
    waits on the human rather than withholding its sign-off, so it never counts as unsigned."""
    return sorted({esc.asker for esc in docket.escalations.values() if esc.state == STANDING})


def unsigned_seats(docket: Docket) -> list[str]:
    parked = set(parked_seats(docket))
    return [a for a in docket.roster if a not in docket.signoffs and a not in parked]


def direction_rule(docket: Docket) -> tuple[bool, str | None, str]:
    unsigned = unsigned_seats(docket)
    if unsigned:
        return False, None, "sign-off missing: " + ",".join(unsigned)
    unnamed = [a for a in docket.roster if docket.backing.get(a) in (None, DECLINED)]
    if unnamed:
        return False, None, "backing not named by: " + ",".join(unnamed)
    real = docket.directions()
    if len(real) > 1:
        return False, None, "seats name different directions: " + ",".join(real)
    if not real:
        return False, None, "no seat named a direction (no_preference never causes consensus)"
    return True, real[0], "every seat backs one direction or holds no preference"


def evaluate(docket: Docket) -> tuple[str, str]:
    unsigned = unsigned_seats(docket)
    if unsigned:
        return GO, "not everyone signed off: " + ",".join(unsigned)
    if answer := _open_effective_blocking(docket):
        return NEEDS_OUTCOME, answer
    states = {item_id: derive(docket, item_id) for item_id in docket.order if not docket.items[item_id].closed}
    moving = sorted(i for i, s in states.items() if s in (DISPUTED, UNSEEN))
    if moving:
        return GO, ("disputed or unseen items: " if docket.mode == "review" else "disputed or unseen topics: ") + ",".join(moving)
    if docket.mode == "plan":
        agreed, token, reason = direction_rule(docket)
        if not agreed:
            return GO, reason
        return _settled(docket, states, f"{reason} ({token})")
    return _settled(docket, states, "no disputed, unseen or unanswered effective-blocking work")


def _settled(docket: Docket, states: dict[str, str], reason: str) -> tuple[str, str]:
    """A run ends agreed only if every open item reached a disposition; work left is the owner's
    when every open item is parked on a human decision."""
    unheard = sorted(i for i, s in states.items() if s == UNHEARD)
    if unheard:
        return UNVETTED, reason + " — but no disposition on: " + ",".join(unheard)
    if parked := parked_items(docket):
        return CONVERGED_PARKED, reason + park_reason(parked)
    return CONSENSUS, reason


def _open_effective_blocking(docket: Docket) -> str | None:
    if blocked := blocking_questions(docket):
        return "unanswered effective-blocking question: " + ",".join(q.id for q in blocked)
    if declined := declined_blocking(docket):
        return "effective-blocking question asked and declined: " + ",".join(q.id for q in declined)
    return None
