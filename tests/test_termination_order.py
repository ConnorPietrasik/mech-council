"""The row order of `termination.evaluate`, and the invariants each row rests on."""

from __future__ import annotations

from mech_council.deliberation import escalations, termination
from mech_council.deliberation.state import ABSTAIN, AGREE, NEEDS_HUMAN, NO_PREFERENCE, Docket, Item
from mech_council.deliberation.termination import CONSENSUS, GO, NEEDS_OUTCOME


def _docket(mode: str, items: list[str], *, signed: list[str] | None = None) -> Docket:
    board = Docket(mode=mode, goal="g", roster=["Agent1", "Agent2", "Agent3"])
    for item in items:
        board.add_item(Item(id=item, claim=f"claim {item}", severity="major", opened_round=0))
    for agent in signed if signed is not None else board.roster:
        board.signoffs[agent] = 1
    return board


def _two_seats_need_a_human(board: Docket, item: str) -> None:
    """Two of three seats escalate the item and both declare the stop: at the bar. The third agrees with it."""
    escalations.record_stance(board, item_id=item, agent="Agent1", stance=NEEDS_HUMAN, note="the premise is a product decision", round_=1)
    escalations.record_stance(board, item_id=item, agent="Agent2", stance=NEEDS_HUMAN, note="the ordering is not ours to pick", round_=1)
    escalations.record_stance(board, item_id=item, agent="Agent3", stance=AGREE, round_=1)
    for agent in ("Agent1", "Agent2"):
        escalations.stop_for(board, qid="H1", agent=agent, round_=1)


def test_an_item_the_council_left_unheard_is_never_reported_as_agreement() -> None:
    """`outcome` is the word a script reads: work that reached no disposition may not hide under `consensus`."""
    review = _docket("review", ["F1"])
    for agent in review.roster:
        escalations.record_stance(review, item_id="F1", agent=agent, stance=ABSTAIN, round_=1)
    outcome, reason = termination.evaluate(review)
    assert outcome == termination.UNVETTED and "F1" in reason, f"three abstentions ended as {outcome}: {reason}"

    plan = _docket("plan", ["T1", "T2"])
    for agent in plan.roster:
        escalations.record_stance(plan, item_id="T1", agent=agent, stance=AGREE, round_=1)
        escalations.record_stance(plan, item_id="T2", agent=agent, stance=ABSTAIN, round_=1)
    plan.backing.update({"Agent1": "plan-a", "Agent2": "plan-a", "Agent3": NO_PREFERENCE})
    outcome, reason = termination.evaluate(plan)
    assert outcome == termination.UNVETTED and "T2" in reason, "one agreed direction does not settle a topic nobody weighed"


def test_a_decision_one_seat_never_signed_cannot_be_reported() -> None:
    """A missing sign-off outranks both ways the docket ends by itself, in either mode."""
    review = _docket("review", ["F1"])
    for agent in review.roster:
        escalations.record_stance(review, item_id="F1", agent=agent, stance=AGREE, round_=1)
    del review.signoffs["Agent3"]

    outcome, reason = termination.evaluate(review)
    assert outcome == GO, f"a review run ended without Agent3's sign-off: {outcome}, {reason}"
    assert "Agent3" in reason

    plan = _docket("plan", ["T1"])
    for agent in plan.roster:
        escalations.record_stance(plan, item_id="T1", agent=agent, stance=AGREE, round_=1)
    plan.backing.update({"Agent1": "plan-a", "Agent2": "plan-a", "Agent3": NO_PREFERENCE})
    del plan.signoffs["Agent3"]

    outcome, reason = termination.evaluate(plan)
    assert outcome == GO, f"the direction rule named a direction while Agent3's sign-off was missing: {outcome}, {reason}"
    assert "Agent3" in reason

    plan.signoffs["Agent3"] = 1  # the signature is the only thing that changed
    assert termination.evaluate(plan)[0] == CONSENSUS, "with the signature in place this docket must be consensus-ready"
    review.signoffs["Agent3"] = 1
    assert termination.evaluate(review)[0] == CONSENSUS, "and the same for review, or the cases above tested the wrong row"


def test_an_escalated_premise_stops_the_run_in_every_mode() -> None:
    """An unanswered effective-blocking question outranks moving work, plan and review alike: the run goes to the bar."""
    plan = _docket("plan", ["T1", "T2"])
    _two_seats_need_a_human(plan, "T1")
    assert termination.unsettled_questions(plan), "the fixture has lost the question this ordering is about"

    outcome, reason = termination.evaluate(plan)
    assert outcome == NEEDS_OUTCOME, f"plan worked topics under an unanswered premise question: {outcome}, {reason}"
    assert reason.startswith("unanswered effective-blocking question")

    review = _docket("review", ["F1", "F2"])
    _two_seats_need_a_human(review, "F1")
    outcome, reason = termination.evaluate(review)
    assert outcome == NEEDS_OUTCOME, f"review worked findings under an unanswered premise question: {outcome}, {reason}"
    assert reason.startswith("unanswered effective-blocking question"), "the moving finding may not be the reason while the question stands"


def test_settling_the_other_work_does_not_answer_the_blocking_question() -> None:
    """The question stands on its own item: settling the other work ends the run at the bar, not in consensus."""
    board = _docket("review", ["F1", "F2"])
    _two_seats_need_a_human(board, "F1")
    assert termination.blocking_questions(board), "the fixture has lost the blocking question this test is about"

    for agent in board.roster:
        escalations.record_stance(board, item_id="F2", agent=agent, stance=AGREE, round_=2)
    outcome, reason = termination.evaluate(board)
    assert outcome == NEEDS_OUTCOME, f"settling F2 answered the question on F1: {outcome}, {reason}"
    assert termination.unsettled_questions(board), "the question must still stand for the bar"


def test_work_parked_on_a_human_decision_is_neither_unsigned_nor_left_behind() -> None:
    """The A3 case: a seat parked on a human decision does not hold out its signature, and a docket whose
    open items are all parked is empty, not unfinished — the run ends parked, in either mode."""
    review = _docket("review", ["F1", "F2"], signed=["Agent3"])
    escalations.record_stance(review, item_id="F1", agent="Agent1", stance=NEEDS_HUMAN, note="a product decision", round_=1)
    escalations.record_stance(review, item_id="F1", agent="Agent2", stance=AGREE, round_=1)
    escalations.record_stance(review, item_id="F1", agent="Agent3", stance=AGREE, round_=1)
    escalations.record_stance(review, item_id="F2", agent="Agent2", stance=NEEDS_HUMAN, note="not ours to pick", round_=1)
    escalations.record_stance(review, item_id="F2", agent="Agent1", stance=AGREE, round_=1)
    escalations.record_stance(review, item_id="F2", agent="Agent3", stance=AGREE, round_=1)
    assert termination.parked_items(review) == ["F1", "F2"], "the fixture has lost the park this test is about"
    assert termination.parked_seats(review) == ["Agent1", "Agent2"], "the holders are the parked seats"

    outcome, reason = termination.evaluate(review)
    assert outcome == termination.CONVERGED_PARKED, f"the parked docket waited on the holders' sign-off: {outcome}, {reason}"
    assert "F1" in reason and "F2" in reason, "the park names the items left to the owner"

    plan = _docket("plan", ["T1"], signed=["Agent2", "Agent3"])
    escalations.record_stance(plan, item_id="T1", agent="Agent1", stance=NEEDS_HUMAN, note="a product decision", round_=1)
    escalations.record_stance(plan, item_id="T1", agent="Agent2", stance=AGREE, round_=1)
    escalations.record_stance(plan, item_id="T1", agent="Agent3", stance=AGREE, round_=1)
    plan.backing.update({"Agent1": "plan-a", "Agent2": "plan-a", "Agent3": NO_PREFERENCE})
    outcome, reason = termination.evaluate(plan)
    assert outcome == termination.CONVERGED_PARKED, f"the direction rule waited on the holder's sign-off: {outcome}, {reason}"


def test_releasing_a_hold_brings_the_signoff_back_into_play() -> None:
    """The exemption is the park itself: a seat that stances away its hold is unsigned again, and so is the docket."""
    review = _docket("review", ["F1"], signed=["Agent2", "Agent3"])
    escalations.record_stance(review, item_id="F1", agent="Agent1", stance=NEEDS_HUMAN, note="a product decision", round_=1)
    escalations.record_stance(review, item_id="F1", agent="Agent2", stance=AGREE, round_=1)
    escalations.record_stance(review, item_id="F1", agent="Agent3", stance=AGREE, round_=1)
    assert termination.parked_items(review) == ["F1"] and termination.parked_seats(review) == ["Agent1"]

    escalations.record_stance(review, item_id="F1", agent="Agent1", stance=AGREE, round_=2)  # the hold is released
    assert termination.parked_items(review) == [] and termination.parked_seats(review) == []
    outcome, reason = termination.evaluate(review)
    assert outcome == GO and "Agent1" in reason, f"the released seat never signed off: {outcome}, {reason}"
