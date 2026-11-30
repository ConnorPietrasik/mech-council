"""The renderers: pure functions of (state, context), so they compare exactly."""

from __future__ import annotations

import re

from mech_council.deliberation import dispositions, escalations, state, termination
from mech_council.prompts.implement import RECORD_HEADINGS
from mech_council.render import docket as docket_render
from mech_council.render import json_report, markdown, preview, report_fix, report_implement, report_plan, report_review
from mech_council.render.context import Interrupted, ReportContext, RosterRow, minimal_report
from mech_council.render.doc import T, Table


def build(mode="review", n=3, goal="g"):
    docket = state.Docket(mode=mode, goal=goal, roster=[f"Agent{i}" for i in range(1, n + 1)])
    docket.chair_name = "Gavel"
    return docket


def item(docket, id_, claim, *, severity="major", raised=("Agent1",), round_=0, evidence="", detail=""):
    entry = state.Item(
        id=id_, claim=claim, evidence=evidence, detail=detail, severity=severity, raised_by=list(raised), opened_round=round_
    )
    docket.add_item(entry)
    return entry


def stance(docket, item_id, agent, value, note="", evidence="", round_=1):
    escalations.record_stance(docket, item_id=item_id, agent=agent, stance=value, note=note, evidence=evidence, round_=round_)


def context(**kw):
    kw.setdefault("project", "/srv/app")
    kw.setdefault("config_path", "/srv/app/council.toml")
    kw.setdefault("council", "review")
    kw.setdefault("outcome", "round_limit_reached")
    kw.setdefault("rounds", 2)
    kw.setdefault("date", "2026-01-01 00:00:00")
    kw.setdefault("sandbox_mib", 512)
    kw.setdefault("member_count", 4)
    kw.setdefault("pi_cli", "/usr/sbin/pi")
    kw.setdefault("pi_version", "pi 1.4.0")
    kw.setdefault(
        "roster",
        [
            RosterRow("Agent1", "Metic", "anthropic/claude-opus-4", 2),
            RosterRow("Agent2", "Senior", "openai/gpt-5.3-codex", 1),
            RosterRow("Agent3", "Coworker", "google/gemini-3.5", 0),
        ],
    )
    kw.setdefault("captions", {"Agent1": "Metic", "Agent2": "Senior", "Agent3": "Coworker"})
    return ReportContext(**kw)


def section(text: str, heading: str) -> str:
    """What one `## ` heading holds, or nothing when the renderer left it out."""
    head = f"## {heading}"
    return "" if head not in text else text[text.index(head) :].split("\n## ")[0]


def listed(text: str, heading: str) -> list[str]:
    """The ask ids a docket section puts in front of the seat."""
    return re.findall(r"^- (H\d+)", section(text, heading), flags=re.MULTILINE)


def ledger(text: str, qid: str) -> str:
    """The report's header line for one ask: its id and every marker it carries."""
    return next(line for line in text.splitlines() if line.startswith(f"### {qid}"))


def plan_docket_with_an_open_ask():
    """A blocking plan run ending with one open ask: two seats, no stop, so it is deferred."""
    docket = build(mode="plan", n=2)
    docket.backing = {"Agent1": "Agent1", "Agent2": "no_preference"}
    docket.approaches["Agent1"] = state.Approach(agent="Agent1", original="do it")
    escalations.raise_question(
        docket, text="is the old table read by anything else?", asker="Agent1", item_id=None, blocking=False, round_=1
    )
    escalations.second(docket, qid="H1", agent="Agent2", round_=1)
    return docket


# ------------------------------------------------------ The single renderer's docket


def test_the_docket_reads_you_and_tags_your_own_entries():
    docket = build()
    item(docket, "F1", "the cache ignores tenants", raised=("Agent1",))
    mine = docket_render.render(docket, "Agent1")
    theirs = docket_render.render(docket, "Agent2")
    assert "[yours]" in mine and "you" in mine  # the prompt text, literally
    assert "[yours]" not in theirs
    assert "Agent1" in theirs, "a peer reads as a bare number, never as a name"


def test_a_closed_item_still_prints_its_id_so_it_can_be_reopened():
    """`agreed`/`rejected` collapse to one *addressable* line."""
    docket = build()
    entry = item(docket, "F1", "a settled claim")
    entry.disposition, entry.closed_round = state.AGREED, 1
    text = docket_render.render(docket, "Agent2")
    assert "F1" in text and "agreed" in text


def test_a_disputed_item_shows_its_hearing_deadline_and_a_split_is_marked_terminal():
    """The seats can see both budgets: the disputed item the round the bar rules on, the split that no challenge reopens."""
    docket = build()
    entry = item(docket, "F1", "the cache ignores tenants")
    stance(docket, "F1", "Agent1", state.AGREE)
    stance(docket, "F1", "Agent2", state.DISAGREE, note="refuted", evidence="x.py:2")
    stance(docket, "F1", "Agent3", state.ABSTAIN)
    dispositions.closure_pass(docket, 1)
    docket.round = 2
    text = docket_render.render(docket, "Agent1")
    open_ = section(text, "Open findings")
    assert "[disputed]" in open_ and "the bar rules in round 4" in open_
    for round_ in (2, 3, 4):
        dispositions.closure_pass(docket, round_)
    assert entry.disposition == state.SPLIT
    text = docket_render.render(docket, "Agent1")
    settled = section(text, "Settled findings")
    assert "F1" in settled and "terminal" in settled


def test_a_folded_id_keeps_a_line_pointing_at_its_survivor():
    """The chair's fold deletes the item, but the docket keeps the id's mapping so a stale reference resolves."""
    docket = build()
    item(docket, "F1", "the cache ignores tenants")
    docket.item_aliases["F2"] = "F1"
    text = docket_render.render(docket, "Agent2")
    folded = section(text, "Folded findings — name the survivor, not the folded id (1)")
    assert "F2 → F1" in folded, "the deleted id still points at the claim that survived"
    assert docket.resolve_item("F2") == "F1"


def test_a_folded_id_reaches_the_final_survivor_when_the_survivor_was_folded_too():
    """A fold of a folded id leaves one pointer per old id, and it reaches the claim that still stands."""
    docket = build()
    item(docket, "F4", "the tenant key is missing from the cache")
    docket.item_aliases["F2"] = "F1"
    docket.item_aliases["F1"] = "F4"
    text = docket_render.render(docket, "Agent2")
    folded = section(text, "Folded findings — name the survivor, not the folded id (2)")
    assert "F2 → F4" in folded, "the old id points at the claim that still stands, not at a fold it has passed"


def test_the_report_prints_folded_ids_so_the_record_keeps_no_silent_gap():
    """A report that numbers to T150 owes a line for every id it deleted, not a hole."""
    docket = build()
    item(docket, "F1", "a settled claim")
    entry = item(docket, "F3", "another settled claim")
    entry.disposition, entry.closed_round = state.AGREED, 1
    docket.item_aliases["F2"] = "F1"
    for render in (report_review.render, report_plan.render):
        text = render(docket, context())
        folded = section(text, "Folded ids — name the survivor, not the folded one (1)")
        assert "F2 → F1" in folded


def test_open_human_requests_print_with_their_effective_class():
    docket = build()
    item(docket, "F1", "a call only a human can make")
    stance(docket, "F1", "Agent1", state.NEEDS_HUMAN, note="which tenant?")
    text = docket_render.render(docket, "Agent2")
    qid = docket.escalations[("F1", "Agent1")].question_id
    assert qid in text, "the open request prints with its H id"
    assert "deferred" in text, "one seat of three is below the bar"
    assert ", deferred: which tenant?" in text, "on the run that waits, the ask line carries the class"


def test_an_answered_question_is_still_shown_to_the_seats_that_must_follow_it():
    """The human's answer is an instruction the council reads, not a line only the report ever gets."""
    docket = build()
    item(docket, "F1", "a call only a human can make")
    stance(docket, "F1", "Agent1", state.NEEDS_HUMAN, note="which tenant key?")
    question = docket.questions[docket.escalations[("F1", "Agent1")].question_id]
    assert "ANSWER" not in docket_render.render(docket, "Agent2")
    question.state, question.answer, question.answer_round = (state.ANSWERED, "the tenant is fixed by contract", 2)
    text = docket_render.render(docket, "Agent2")
    assert "ANSWER (authoritative): the tenant is fixed by contract" in text
    open_asks, answers = text.split("## Human answers", 1)
    assert question.id in answers and "answered, round 2" in answers
    assert question.id not in open_asks, "an answered ask prints as an answer, not as a question still holding the run"


def test_a_multi_line_claim_holds_its_docket_heading():
    """Item text prints on single-line surfaces — the docket heading chief among them — so it enters collapsed."""
    docket = build()
    entry = item(docket, "F1", "the gate\naccepts an empty output\nand still passes | plainly", evidence="gate\nruns here")
    assert entry.claim == "the gate accepts an empty output and still passes | plainly"
    assert entry.evidence == "gate runs here"
    heading = [line for line in docket_render.render(docket, "Agent1").splitlines() if line.startswith("### F1")]
    assert len(heading) == 1 and entry.claim in heading[0], "the whole claim sits on the heading line"


def test_a_table_cell_carries_a_pipe_and_newline_without_breaking_its_row():
    cell = Table(header=(T("finding"), T("claim")), rows=((T("F1"), T("a | b\nc")), (T("F2"), T("a \\| b"))))
    rows = markdown.block_lines(cell)
    assert all(row.replace("\\|", "").count("|") == 3 for row in rows), rows
    assert rows[-1] == "| F2 | a \\| b |", "an already-escaped pipe is not escaped again"


# ------------------------------------------------------ The review report


def test_the_report_is_a_pure_function_of_state_and_context():
    docket = build()
    item(docket, "F1", "the cache ignores tenants", evidence="cache.py:12")
    for agent in docket.roster:
        stance(docket, "F1", agent, state.AGREE)
    first = report_review.render(docket, context())
    assert first == report_review.render(docket, context()), "no clock, no randomness"
    assert "cache.py:12" in first


def test_every_bucket_lands_where_the_spec_puts_it():
    docket = build()
    item(docket, "F1", "everyone agrees")
    for agent in docket.roster:
        stance(docket, "F1", agent, state.AGREE)
    dispositions.closure_pass(docket, 1)
    item(docket, "F2", "two seats clash")
    stance(docket, "F2", "Agent1", state.AGREE)
    stance(docket, "F2", "Agent2", state.DISAGREE, evidence="x.py:1")
    item(docket, "F3", "nobody looked", raised=("Agent3",))
    text = report_review.render(docket, context(outcome="round_limit_reached"))
    agreed_line, disputed_line, unseen_line = (text.index("everyone agrees"), text.index("two seats clash"), text.index("nobody looked"))
    assert text.index("## Consensus findings") < agreed_line
    assert text.index("## Disputed findings") < disputed_line
    assert text.index("## Never vetted") < unseen_line
    assert "F3" in text[text.index("## Never vetted") :]


def test_the_converged_parked_header_names_the_parked_items():
    docket = build()
    item(docket, "F1", "a hold", raised=("Agent1",))
    item(docket, "F8", "another hold", raised=("Agent1",))
    for entry in (docket.items["F1"], docket.items["F8"]):
        stance(docket, entry.id, "Agent1", state.NEEDS_HUMAN, note="the owner's call")
        for agent in docket.roster:
            if agent != "Agent1":
                stance(docket, entry.id, agent, state.AGREE)
    parked = termination.parked_items(docket)
    assert parked == ["F1", "F8"], "the two standing holds are the park"
    text = report_review.render(docket, context(outcome="converged_parked", human="none", parked=parked))
    header = text.split("\n## ")[0]
    assert "outcome: **converged_parked**" in header and "parked on: `F1, F8`" in header
    plain_header = report_review.render(docket, context()).split("\n## ")[0]
    assert "parked on" not in plain_header, "an outcome without a park prints no parked line"


def test_the_json_run_carries_the_parked_items():
    docket = build()
    item(docket, "F1", "a hold", raised=("Agent1",))
    item(docket, "F8", "another hold", raised=("Agent1",))
    for entry in (docket.items["F1"], docket.items["F8"]):
        stance(docket, entry.id, "Agent1", state.NEEDS_HUMAN, note="the owner's call")
        for agent in docket.roster:
            if agent != "Agent1":
                stance(docket, entry.id, agent, state.AGREE)
    out = json_report.build(docket, context(outcome="converged_parked", human="none", parked=termination.parked_items(docket)))
    assert out["run"]["outcome"] == "converged_parked" and out["run"]["parked"] == ["F1", "F8"]
    assert "parked" not in json_report.build(docket, context())["run"], "no park, no key"


def test_a_parked_item_carries_the_council_default_and_assumption():
    docket = build()
    item(docket, "F1", "a hold", raised=("Agent1",))
    stance(docket, "F1", "Agent1", state.NEEDS_HUMAN, note="the owner's call")
    for agent in docket.roster:
        if agent != "Agent1":
            stance(docket, "F1", agent, state.AGREE)
    docket.items["F1"].parked_default = "the status quo stands"
    docket.items["F1"].parked_assumption = "the owner may still choose otherwise"
    text = report_review.render(docket, context(outcome="converged_parked", human="none", parked=["F1"]))
    parked = section(text, "Not fully vetted")
    assert "council default (no human on this run): the status quo stands" in parked
    assert "assumption: the owner may still choose otherwise" in parked
    entries = json_report.build(docket, context(outcome="converged_parked", human="none", parked=["F1"]))["items"]
    entry = next(entry for entry in entries if entry["id"] == "F1")
    assert entry["parked_default"] == "the status quo stands" and entry["parked_assumption"] == "the owner may still choose otherwise"
    unlisted = section(report_review.render(docket, context(outcome="converged_parked", human="none")), "Not fully vetted")
    assert "council default" not in unlisted, "a default the run did not park on is not the run's to print"
    assert "parked_default" not in json_report.build(docket, context(outcome="converged_parked", human="none"))["items"][0]
    docket.items["F1"].parked_default = ""
    docket.items["F1"].parked_assumption = ""
    plain = section(report_review.render(docket, context()), "Not fully vetted")
    assert "council default" not in plain, "no consolidation, no line"


def test_a_split_item_is_reported_as_a_split_not_a_consensus():
    docket = build()
    item(docket, "F1", "the bar never met")
    stance(docket, "F1", "Agent1", state.AGREE)
    stance(docket, "F1", "Agent2", state.DISAGREE, note="refuted", evidence="x.py:2")
    stance(docket, "F1", "Agent3", state.ABSTAIN)
    for round_ in (1, 2, 3, 4):
        dispositions.closure_pass(docket, round_)
    assert docket.items["F1"].disposition == state.SPLIT
    text = report_review.render(docket, context())
    split = section(text, "Split findings")
    assert "F1" in split and "the bar never met" in split
    assert "F1" not in section(text, "Consensus findings"), "a split is not a consensus"


def test_an_item_nobody_stanced_says_who_never_saw_it():
    docket = build()
    item(docket, "F1", "an unexamined claim", raised=("Agent1",))
    stance(docket, "F1", "Agent1", state.AGREE)
    text = report_review.render(docket, context())
    section = text[text.index("## Never vetted") :]
    assert "F1" in section
    assert "Senior (Agent2)" in section and "Coworker (Agent3)" in section, "the gap ladder: the seats that never saw it are named"


def test_an_item_every_seat_declined_is_reported_as_a_decline_not_a_miss():
    """A survived gap is an inert abstention, so the item is `unheard`."""
    docket = build()
    item(docket, "F1", "nobody would touch it")
    for agent in docket.roster:
        record = state.Stance(stance=state.ABSTAIN, round=1)
        record.declined = True
        docket.stances.setdefault("F1", {})[agent] = record
    text = report_review.render(docket, context(outcome="stalemate"))
    heard = text[text.index("## Not fully vetted") : text.index("## Disputed")]
    assert "nobody would touch it" in heard, "an unheard item is still reported"
    assert "`declined`" in heard and "not vetted by" in heard
    assert "Every item reached every seat" in text, "nothing was unseen"


def test_a_held_item_names_its_holders_instead_of_listing_them_as_not_vetted():
    docket = build()
    item(docket, "F1", "a lane rule the owner must pick")
    stance(docket, "F1", "Agent1", state.NEEDS_HUMAN, note="the owner's call")
    stance(docket, "F1", "Agent2", state.NEEDS_HUMAN, note="the same question")
    stance(docket, "F1", "Agent3", state.AGREE)
    text = report_review.render(docket, context())
    heard = text[text.index("## Not fully vetted") : text.index("## Disputed")]
    assert "standing question H1 from Metic (Agent1)" in heard, "the holder is named by the standing question they raised"
    assert "standing question H1 from Senior (Agent2)" in heard, "the holder is named by the standing question they raised"
    assert "not vetted by" not in heard, "a refusal to close is not a failure to vet"


def test_a_lapsed_hold_on_an_agreed_item_is_named_but_not_listed_as_not_vetted():
    docket = build()
    entry = item(docket, "F1", "a settled claim")
    entry.disposition, entry.closed_round = state.AGREED, 2
    stance(docket, "F1", "Agent1", state.NEEDS_HUMAN, note="the owner's call")
    for agent in ("Agent2", "Agent3"):
        stance(docket, "F1", agent, state.AGREE)
    escalations.demote(docket.escalations[("F1", "Agent1")], 2)
    finding = section(report_review.render(docket, context()), "Consensus findings")
    assert "Metic (Agent1)" in finding, "the lapsed holder is still named"
    assert "not vetted by" not in finding, "a hold that no longer stands is not a failure to vet"


def test_a_hold_a_refused_challenge_left_standing_is_not_reported_as_lapsed():
    """A challenger whose needs_human ran out of reopens keeps a standing escalation on the closed item."""
    docket = build()
    entry = item(docket, "F1", "a settled claim")
    entry.disposition, entry.closed_round = state.AGREED, 5
    entry.reopen_count = dispositions.MAX_REOPENS
    for agent in ("Agent1", "Agent2"):
        stance(docket, "F1", agent, state.AGREE)
    stance(docket, "F1", "Agent3", state.NEEDS_HUMAN, note="the owner's call")
    finding = section(report_review.render(docket, context()), "Consensus findings")
    assert "held, still standing: Coworker (Agent3)" in finding, "the escalation stands, so the hold is not lapsed"
    assert "no longer standing" not in finding


def test_the_docket_keeps_an_unbacked_ask_where_a_seat_can_back_it():
    docket = build()
    escalations.raise_question(docket, text="which palette?", asker="Agent1", item_id=None, blocking=False, round_=1)
    before = docket_render.render(docket, "Agent2")
    assert listed(before, "Asks not put to the human") == ["H1"] and listed(before, "Questions for the human") == []
    assert "until you `second` it" in before, "a peer is the seat that can back it"
    assert "only a peer can `second` it" in docket_render.render(docket, "Agent1"), "the seat that asks it has nothing to second"
    escalations.second(docket, qid="H1", agent="Agent2", round_=1)
    after = docket_render.render(docket, "Agent2")
    assert listed(after, "Questions for the human") == ["H1"] and listed(after, "Asks not put to the human") == []


def test_the_docket_tells_an_asker_which_peer_answered_it():
    docket = build()
    escalations.raise_question(docket, text="which palette?", asker="Agent1", item_id=None, blocking=False, round_=1)
    escalations.second(docket, qid="H1", agent="Agent2", round_=1)
    escalations.answer_by_seat(docket, qid="H1", agent="Agent3", text="the tokens file names it")
    assert "Agent3: the tokens file names it" in docket_render.render(docket, "Agent1")
    assert "only you can call that answer not enough" in docket_render.render(docket, "Agent1"), "only the raiser reopens it"
    assert "only Agent1 can call it not enough" in docket_render.render(docket, "Agent2"), "and this seat cannot"


def test_the_docket_shows_an_answer_the_fold_stopped_counting():
    """The seat that answered a peer's ask from the workspace now asks it too: the answer stays printed."""
    docket = build()
    escalations.raise_question(docket, text="which palette?", asker="Agent1", item_id=None, round_=1)
    escalations.raise_question(docket, text="which colour file?", asker="Agent2", item_id=None, round_=1)
    escalations.answer_by_seat(docket, qid="H1", agent="Agent2", text="the tokens file names it", round_=1)
    escalations.merge_asks(docket, groups=[{"canonical": "H1", "duplicates": ["H2"]}], round_=2)
    text = docket_render.render(docket, "Agent1")
    assert listed(text, "Questions for the human") == ["H1"]
    assert "the tokens file names it" in text and "answered it and asks it still" in text


def test_the_docket_never_asks_a_seat_to_second_one_the_human_answered():
    """The second-seat advice is for an open ask; this one is settled and only its asker walked off."""
    docket = build()
    escalations.raise_question(docket, text="which palette?", asker="Agent1", item_id=None, blocking=False, round_=1)
    escalations.second(docket, qid="H1", agent="Agent2", round_=1)
    docket.questions["H1"].state, docket.questions["H1"].answer = state.ANSWERED, "brand-primary"
    escalations.retract(docket, qid="H1", agent="Agent1", round_=2)
    text = docket_render.render(docket, "Agent2")
    assert "ANSWER (authoritative): brand-primary" in text
    assert "no second seat" not in text


def test_open_questions_print_with_answer_or_skip_and_their_effective_class():
    docket = build()
    item(docket, "F1", "a call")
    stance(docket, "F1", "Agent1", state.NEEDS_HUMAN, note="which tenant?")
    question = docket.questions[docket.escalations[("F1", "Agent1")].question_id]
    text = report_review.render(docket, context(outcome="needs_human"))
    assert question.id in text and "standing" in text.lower(), "the review report's end state"
    question.state, question.answer, question.answer_round = (state.ANSWERED, "the tenant is fixed", 2)
    answered = report_review.render(docket, context(outcome="consensus"))
    assert "the tenant is fixed" in answered


def test_a_standing_question_carries_its_class_only_on_the_run_that_waits():
    """The standing-question line under a finding: the class is a run fact in a run that never waits."""
    docket = build()
    item(docket, "F1", "a call only a human can make")
    stance(docket, "F1", "Agent1", state.NEEDS_HUMAN, note="which tenant?")
    stance(docket, "F1", "Agent2", state.AGREE, note="the tokens file names it")
    vetted = section(report_review.render(docket, context(outcome="needs_human")), "Not fully vetted")
    assert "standing question H1 from Metic" in vetted and "(deferred)" in vetted
    docket.human = "none"
    docket.questions["H1"].markers.append(escalations.NO_HUMAN)
    vetted = section(report_review.render(docket, context(human="none", outcome="converged_parked")), "Not fully vetted")
    assert "standing question H1 from Metic" in vetted
    assert "(deferred)" not in vetted and "(effective-blocking)" not in vetted, "the header says the council was never asked"


def test_the_seats_docket_carries_no_class_in_a_run_that_never_waits():
    docket = build()
    docket.human = "none"
    item(docket, "F1", "a call only a human can make")
    stance(docket, "F1", "Agent1", state.NEEDS_HUMAN, note="which tenant?")
    docket.questions["H1"].markers.append(escalations.NO_HUMAN)
    text = docket_render.render(docket, "Agent2")
    assert "needs_human from Agent1: which tenant?" in text
    assert "(deferred)" not in text and "(effective-blocking)" not in text, "the run's posture is not a class per ask"
    assert ", asked: which tenant?" in text, "the ask line carries the ask's state, not the run's"


def test_the_seats_docket_states_the_posture_a_checkpoint_heading_would_carry():
    """The docket has no checkpoint heading: a run that never waits or never asks says so in its header,
    and on a run with no human the asks are not listed as questions for one."""
    for human, posture in (
        ("non_blocking", "the run never waits on the council's questions"),
        ("none", "no human on this run: the asks are the report's, not a checkpoint's"),
    ):
        docket = build()
        docket.human = human
        escalations.raise_question(docket, text="which tenant?", asker="Agent1", item_id=None, round_=1)
        escalations.second(docket, qid="H1", agent="Agent2", round_=1)
        text = docket_render.render(docket, "Agent3")
        assert posture in text, human
        if human == "none":
            assert "## Questions the council raised (1)" in text
            assert "## Questions for the human" not in text
    assert "never waits" not in docket_render.render(build(), "Agent3"), "the default posture says nothing new"


def test_the_effective_class_prints_for_an_open_ask_but_not_for_a_retired_one():
    """On the run that waits, an open ask carries its class; once it is retired, its fate is its own lines, not a class."""
    docket = build()
    item(docket, "F1", "a call")
    stance(docket, "F1", "Agent1", state.NEEDS_HUMAN, note="which tenant?")
    qid = docket.escalations[("F1", "Agent1")].question_id
    text = report_review.render(docket, context(outcome="needs_human"))
    assert "effective class" in section(text, "Open questions") and "deferred" in ledger(text, qid)
    escalations.retract(docket, qid=qid, agent="Agent1", round_=2)
    dropped = report_review.render(docket, context(outcome="consensus"))
    assert "effective class" not in section(dropped, "Open questions")


def test_an_item_less_question_prints_without_an_item_line():
    """A question never stands in for the finding it was raised on."""
    docket = build()
    escalations.raise_question(docket, text="what is the retention policy?", asker="Agent2", item_id=None, blocking=False, round_=1)
    text = report_review.render(docket, context(outcome="round_limit_reached"))
    section = text[text.index("## Open questions") : text.index("## Round-by-round")]
    assert "what is the retention policy?" in section
    assert "item:" not in section, "no item line for an item-less question"


def test_the_report_tells_the_human_which_ask_no_seat_backed():
    docket = build()
    escalations.raise_question(docket, text="which palette?", asker="Agent1", item_id=None, blocking=False, round_=1)
    text = report_review.render(docket, context(outcome="consensus"))
    assert "unseconded" in ledger(text, "H1")
    assert "no second seat" in section(text, "Open questions")


def test_an_ask_a_seat_answered_is_not_reported_as_short_a_second_seat():
    """Two seats asked and a third settled it: reporting nobody backed it would be wrong."""
    docket = build()
    escalations.raise_question(docket, text="which palette?", asker="Agent1", item_id=None, blocking=False, round_=1)
    escalations.second(docket, qid="H1", agent="Agent2", round_=1)
    escalations.answer_by_seat(docket, qid="H1", agent="Agent3", text="the tokens file names it")
    text = report_review.render(docket, context(outcome="consensus"))
    assert "settled" in ledger(text, "H1") and "unseconded" not in ledger(text, "H1")
    assert "the tokens file names it" in section(text, "Open questions")


def test_a_retracted_ask_is_reported_as_dropped_by_named_seat():
    docket = build()
    escalations.raise_question(docket, text="which palette?", asker="Agent1", item_id=None, blocking=False, round_=1)
    escalations.retract(docket, qid="H1", agent="Agent1", round_=2)
    text = report_review.render(docket, context(outcome="consensus"))
    assert "withdrawn" in ledger(text, "H1") and "Metic" in section(text, "Open questions")


def test_a_withdrawn_hold_never_reads_as_the_ask_being_withdrawn():
    """A seat's needs_human hold can end while the seat still backs the ask: the ask stays standing,
    its header carries no retraction mark, and the hold's exit is named in the block."""
    docket = build()
    item(docket, "F1", "a call")
    stance(docket, "F1", "Agent1", state.NEEDS_HUMAN, note="which tenant?")
    stance(docket, "F1", "Agent2", state.NEEDS_HUMAN, note="which tenant?")
    stance(docket, "F1", "Agent3", state.NEEDS_HUMAN, note="which tenant?")
    stance(docket, "F1", "Agent3", state.AGREE, note="the tokens file names it")
    escalations.second(docket, qid="H1", agent="Agent3", round_=2)
    text = report_review.render(docket, context())
    header = ledger(text, "H1")
    assert "withdrawn" not in header, header
    block = section(text, "Open questions")
    h1 = block[block.index("### H1") :]
    end = next(line for line in h1.splitlines() if "end state" in line)
    assert "standing" in end and "withdrawn" not in end
    assert "hold withdrawn by Coworker (Agent3) in round 1" in block
    f1 = section(text, "Not fully vetted")
    assert "standing question H1 from Metic (Agent1)" in f1
    assert "standing question H1 from Coworker (Agent3)" not in f1


def test_a_released_holds_retraction_prints_once():
    """The ask a hold raised goes with the hold: a sole asker's release prints as the hold's
    line, not as a second retraction line for the ask it carries."""
    docket = build()
    item(docket, "F1", "a call")
    stance(docket, "F1", "Agent1", state.NEEDS_HUMAN, note="which tenant?")
    stance(docket, "F1", "Agent1", state.AGREE, note="the tokens file names it")
    text = report_review.render(docket, context())
    header = ledger(text, "H1")
    assert "withdrawn" in header, header
    block = section(text, "Open questions")
    assert "hold withdrawn by Metic (Agent1) in round 1" in block
    assert "retracted by" not in block


def test_a_retired_hold_never_masks_the_answer_it_covered():
    """Retiring the holds a human answer covered must not print as the ask's own state."""
    docket = build()
    item(docket, "F1", "a call")
    stance(docket, "F1", "Agent1", state.NEEDS_HUMAN, note="which tenant?")
    question = docket.questions["H1"]
    question.state, question.answer, question.answer_round = state.ANSWERED, "the tokens file", 2
    escalation = docket.escalations[("F1", "Agent1")]
    escalation.state, escalation.end_round = state.RETIRED, 2
    text = report_review.render(docket, context(outcome="consensus"))
    header = ledger(text, "H1")
    assert "answered" in header and "retired" not in header, header
    assert "hold retired by Metic (Agent1) in round 2" in section(text, "Open questions")


def test_a_demoted_hold_marks_the_ask_undefended_not_demoted():
    """A challenge the asker never answered demotes the hold and drops the asker from the ask:
    the ask keeps standing behind its remaining seat and carries the undefended mark, while the
    demotion and the missing defense print as the hold's lines."""
    docket = build()
    item(docket, "F1", "a call")
    stance(docket, "F1", "Agent1", state.NEEDS_HUMAN, note="which tenant?")
    escalations.second(docket, qid="H1", agent="Agent2", round_=1)
    escalation = docket.escalations[("F1", "Agent1")]
    # the engine's demotion, in its order: demote, release the stop, drop the hold's ask
    escalations.demote(escalation, 2)
    escalations.release_stops(docket, item_id="F1", agent="Agent1")
    escalations.drop_ask(docket, escalation, "Agent1", 2)
    text = report_review.render(docket, context())
    header = ledger(text, "H1")
    assert "undefended" in header and "demoted" not in header, header
    block = section(text, "Open questions")
    assert "hold demoted by Metic (Agent1) in round 2" in block
    assert "no defense: Metic (Agent1) did not answer the challenge" in block
    assert "asked by: Senior (Agent2)" in block


def test_a_folded_ask_still_names_who_raised_it():
    """The fold moves the askers onto the survivor and empties the folded id's list: neither report
    may print the folded ask as nobody's."""
    docket = build()
    escalations.raise_question(docket, text="which tenant owns the cache key?", asker="Agent1", item_id=None, blocking=False, round_=1)
    escalations.raise_question(docket, text="who is accountable for tenancy?", asker="Agent2", item_id=None, blocking=False, round_=1)
    _, reason = escalations.merge_asks(docket, groups=[{"canonical": "H1", "duplicates": ["H2"]}], round_=2)
    assert reason == "" and docket.questions["H2"].askers == [], "the fold is the case this test stands on"

    block = section(report_review.render(docket, context()), "Open questions").split("### H2")[1]
    assert "asked by: Senior" in block and "(nobody" not in block

    human_input = section(report_plan.render_record(docket, context(mode="plan")), "Human input")
    line = next(row for row in human_input.splitlines() if row.startswith("- H2"))
    assert "Senior" in line and "(nobody)" not in line


def test_a_human_answer_is_attributed_to_the_human_never_to_a_seat():
    docket = build()
    item(docket, "F1", "a call")
    stance(docket, "F1", "Agent2", state.NEEDS_HUMAN, note="which gate?")
    question = docket.questions[docket.escalations[("F1", "Agent2")].question_id]
    question.state, question.answer, question.answer_round = (state.ANSWERED, "the e2e suite", 2)
    text = report_review.render(docket, context())
    line = [row for row in text.splitlines() if "the e2e suite" in row][0]
    assert "Agent" not in line, f"a seat is credited with the human's answer: {line}"
    assert "the e2e suite" in text.split("## Open questions for the human")[1], "it is reported under the human's own section"


def test_a_no_human_ask_is_reported_as_recorded_never_asked():
    """`human = none`: the ask reaches the report with its own marker, and the section is not addressed to a human."""
    docket = build()
    docket.human = "none"
    escalations.raise_question(docket, text="which palette?", asker="Agent1", item_id=None, blocking=False, round_=1)
    escalations.second(docket, qid="H1", agent="Agent2", round_=1)
    docket.questions["H1"].markers.append(escalations.NO_HUMAN)
    text = report_review.render(docket, context(human="none", outcome="consensus"))
    assert "## Questions the council raised" in text, "the run has no human to address"
    assert "no_human" in ledger(text, "H1")
    assert "unasked" not in ledger(text, "H1") and "unanswered" not in ledger(text, "H1")
    assert "asked to stop the run" not in text, "the stop machinery never existed on this run"
    questions = section(text, "Questions the council raised")
    assert "effective class" not in questions, "a run that never asks defers every ask, and the header says so"
    assert "deferred" not in ledger(text, "H1"), "the marker would repeat the run's posture on every ask"
    assert "standing" not in questions and "end state: **deferred**" in questions, "the open ask is deferred, not standing"


def test_the_plan_report_names_the_class_of_an_assumed_ask_only_on_the_run_that_waits():
    """An assumption's kind says why the ask was not answered; the class says only whether the run waited."""
    docket = build(mode="plan", n=2)
    docket.backing = {"Agent1": "Agent1", "Agent2": "no_preference"}
    docket.approaches["Agent1"] = state.Approach(agent="Agent1", original="do it")
    escalations.raise_question(
        docket, text="is the old table read by anything else?", asker="chair", item_id=None, blocking=False, round_=1
    )
    text = report_plan.render(docket, context(mode="plan", outcome="round_limit_reached"))
    assert "(H1, deferred)" in text, "on the run that waits, the assumption names the ask's class"
    docket.human = "none"
    docket.questions["H1"].markers.append(escalations.NO_HUMAN)
    recorded = report_plan.render(docket, context(mode="plan", outcome="round_limit_reached", human="none"))
    assert "(H1, deferred)" not in recorded, "a run that never asks defers every ask; the header says so"
    assert "no human on this run" in recorded


def test_the_plan_assumption_says_the_class_once_when_kind_already_says_it():
    """kind and the class can be the same word: the line must not print it twice."""
    docket = build(mode="plan", n=2)
    docket.backing = {"Agent1": "Agent1", "Agent2": "no_preference"}
    docket.approaches["Agent1"] = state.Approach(agent="Agent1", original="do it")
    escalations.raise_question(docket, text="is the old table read by anything else?", asker="Agent1", item_id=None, round_=1)
    escalations.second(docket, qid="H1", agent="Agent2", round_=1)
    text = report_plan.render(docket, context(mode="plan", outcome="round_limit_reached"))
    assert "**deferred** (H1): " in text
    assert "(H1, deferred)" not in text


def test_an_assumed_ask_the_run_waited_on_is_standing_not_deferred():
    """The run ended owing a blocking ask, not deferring it: the kind says standing, and the class
    still says the run waited. `deferred` as the kind would contradict the class on the same line."""
    docket = plan_docket_with_an_open_ask()
    escalations.stop_for(docket, qid="H1", agent="Agent1", round_=1)
    escalations.stop_for(docket, qid="H1", agent="Agent2", round_=1)
    text = report_plan.render(docket, context(mode="plan", outcome="needs_human"))
    assumptions = section(text, "Assumptions")
    assert "**standing** (H1, blocking): " in assumptions, "an owed blocking ask is standing; deferred would say the run went on without it"
    assert "nothing was assumed in its place" in assumptions
    assert "whatever the seats did in its place" not in assumptions, "an owed ask was not assumed past"


def test_a_moot_ask_in_the_plan_ledger_is_moot_not_standing():
    """The council settled the ask's item under it: the ledger says moot — `standing` would say the
    run waited on it, `deferred` would say its answer was assumed in its place."""
    docket = build(mode="plan")
    item(docket, "F1", "a call only a human can make")
    stance(docket, "F1", "Agent1", state.NEEDS_HUMAN, note="which tenant?")
    stance(docket, "F1", "Agent2", state.AGREE, note="the tokens file names it")
    stance(docket, "F1", "Agent3", state.AGREE, note="same")
    qid = docket.escalations[("F1", "Agent1")].question_id
    escalations.retire(docket.escalations[("F1", "Agent1")], 2)  # the hold goes, the ask stays open
    # what the engine does at a closure: close the item, then moot the asks it answers
    for event, fields in dispositions.closure_pass(docket, 2):
        if event == "item_closed" and fields["disposition"] != state.SPLIT:
            escalations.moot_item_asks(docket, item_id=fields["id"], disposition=fields["disposition"], round_=2)
    assert docket.items["F1"].closed, "the settlement the moot marker records"
    text = report_plan.render_record(docket, context(mode="plan"))
    human_input = section(text, "Human input")
    assert f"{qid} (moot)" in human_input
    assert "standing" not in human_input and "deferred" not in human_input
    assert "moot with F1" in human_input and "nothing was assumed in its place" in human_input


def test_a_no_human_ask_in_the_plan_ledger_is_never_asked_not_standing():
    """`human = none`: the ledger says the ask was never asked, not that it stands unsettled — the
    run kept going on its own, so "standing" and "never settled" would both say it is waiting."""
    docket = build(mode="plan")
    docket.human = "none"
    escalations.raise_question(docket, text="which palette?", asker="Agent1", item_id=None, blocking=False, round_=1)
    escalations.second(docket, qid="H1", agent="Agent2", round_=1)
    docket.questions["H1"].markers.append(escalations.NO_HUMAN)
    text = report_plan.render_record(docket, context(human="none"))
    human_input = section(text, "Human input")
    assert "H1 (never asked)" in human_input
    assert "no human to answer it" in human_input
    assert "standing" not in human_input and "never settled" not in human_input


def test_a_held_back_ask_in_the_plan_ledger_is_unseconded_not_standing():
    """A single seat's ask that no second seat backs is held back, not settled: the ledger says
    unseconded — `standing` would say the run is waiting, and `never settled` would say the council
    assumed an answer in its place."""
    docket = build(mode="plan")
    escalations.raise_question(docket, text="which palette?", asker="Agent1", item_id=None, round_=1)
    docket.questions["H1"].markers.append(escalations.UNBACKED)
    text = report_plan.render_record(docket, context())
    human_input = section(text, "Human input")
    assert "H1 (unseconded)" in human_input
    assert "never put this to you" in human_input
    assert "standing" not in human_input and "never settled" not in human_input


def test_a_passover_ask_in_a_never_waiting_plan_ledger_is_unanswered_not_standing():
    """A run that never waits defers its open asks: the one it showed and the human passed over is
    unanswered — `standing` would say the run is waiting on an answer that will never come."""
    docket = build(mode="plan")
    docket.human = "non_blocking"
    escalations.raise_question(docket, text="which palette?", asker="Agent1", item_id=None, round_=1)
    escalations.second(docket, qid="H1", agent="Agent2", round_=1)
    docket.questions["H1"].markers.append("unanswered")
    text = report_plan.render_record(docket, context(human="non_blocking"))
    human_input = section(text, "Human input")
    assert "H1 (unanswered)" in human_input
    assert "standing" not in human_input


def test_an_open_ask_the_run_did_not_wait_on_is_deferred_not_standing():
    """The run that waits ended below the ask's bar: the ledger says `deferred`, as the assumptions
    already do — `standing` would say the run is still waiting on it."""
    docket = plan_docket_with_an_open_ask()
    human_input = section(report_plan.render_record(docket, context(mode="plan", outcome="consensus")), "Human input")
    assert "H1 (deferred)" in human_input
    assert "standing" not in human_input, "the run ended without the bar: it owes nothing here"
    assumptions = section(report_plan.render(docket, context(mode="plan", outcome="consensus")), "Assumptions")
    assert "**deferred** (H1): " in assumptions, "the ledger and the assumptions agree on the word"


def test_a_passover_ask_on_the_waiting_run_is_unanswered_not_standing():
    """Shown at the run's end and passed over: the ledger says `unanswered` — `standing` would say
    the run is waiting on an answer that will never come, for an ask it never waited on."""
    docket = plan_docket_with_an_open_ask()
    docket.questions["H1"].markers.append("unanswered")
    human_input = section(report_plan.render_record(docket, context(mode="plan", outcome="consensus")), "Human input")
    assert "H1 (unanswered)" in human_input
    assert "standing" not in human_input


def test_an_owed_ask_the_human_passed_is_unanswered_and_still_owed():
    """The run ended waiting on the blocking ask the human passed over: the ledger says the human
    was shown it and never answered, and names the debt — nothing was assumed in its place."""
    docket = plan_docket_with_an_open_ask()
    escalations.stop_for(docket, qid="H1", agent="Agent1", round_=1)
    escalations.stop_for(docket, qid="H1", agent="Agent2", round_=1)
    docket.questions["H1"].markers.append("unanswered")
    ctx = context(mode="plan", outcome="needs_human")
    human_input = section(report_plan.render_record(docket, ctx), "Human input")
    assert "H1 (unanswered)" in human_input
    assert "the run ended owing this: nothing was assumed in its place" in human_input
    assumptions = section(report_plan.render(docket, ctx), "Assumptions")
    assert "**unanswered** (H1, blocking)" in assumptions, "the class is still printed: the run waited"
    assert "the run ended owing this" in assumptions


def test_the_report_header_names_the_posture_that_never_waits_or_never_asks():
    for human, wanted, title in (
        ("non_blocking", "the run never waited", "Open questions for the human"),
        ("none", "the council was never asked", "Questions the council raised"),
    ):
        docket = build()
        docket.human = human  # the run's own record of the posture; the context carries the same
        text = report_review.render(docket, context(human=human))
        assert f"- questions: {human}" in text and wanted in text, human
        assert f"## {title}" in text, "the section title says the posture the header says"
    plain = report_review.render(build(), context())
    assert "- questions:" not in plain, "the default posture says nothing new"


def test_a_consensus_item_with_a_no_human_ask_carries_the_caveat():
    docket = build()
    item(docket, "F1", "a call")
    for agent in docket.roster:
        stance(docket, "F1", agent, state.AGREE)
    escalations.raise_question(docket, text="which tenant?", asker="Agent1", item_id="F1", round_=1)
    docket.questions["H1"].markers.append(escalations.NO_HUMAN)
    dispositions.closure_pass(docket, 1)
    text = report_review.render(docket, context(human="none", outcome="consensus"))
    assert "no human to answer it" in section(text, "Consensus findings")


def test_the_sandbox_journal_is_rendered_per_member_with_its_markers():
    docket = build()
    item(docket, "F1", "a finding from an artifact")
    docket.items["F1"].markers.append("sandbox_artifact")
    ctx = context(
        journal=[
            {"member": "Metic", "file_base": "seat1-metic", "sandbox_mib": 512, "created": ["src/x.py"], "modified": [], "deleted": []}
        ]
    )
    for agent in docket.roster:
        stance(docket, "F1", agent, state.AGREE)
    dispositions.closure_pass(docket, 1)
    text = report_review.render(docket, ctx)
    assert "seat1-metic" in text and "src/x.py" in text
    assert "sandbox_artifact" in text, "a finding citing a sandbox artifact is marked"


def test_an_in_place_report_never_claims_a_sandbox():
    """Nothing was journaled and nothing was quarantined, so neither section may say otherwise."""
    docket = build()
    entry = item(docket, "F1", "the write failed", evidence="mv: Invalid cross-device link")
    entry.markers.append("sandbox_limit")
    text = report_review.render(docket, context(in_place=True, verbosity=1))
    assert "- workspace: in place" in text and "sandbox_mib" not in text, "the header names the shared tree, not a cap"
    assert "## Project writes" in text and "## Sandbox writes" not in text
    assert "git status" in text, "the report says where what the members wrote went"
    assert "## Filesystem refusals" in text and "## Sandbox limits" not in text
    assert "F1" in text[text.index("## Filesystem refusals") :], "the refusal is still reported, under its real name"
    assert "no write journal, no namespaces, no sweep" in text, "the manifest's own description says what it cannot hold"


def test_a_header_never_told_about_the_sinks_says_nothing_about_them():
    """The note is the header's only claim about bytes: unset, it must not parenthesise a guess."""
    rows = [row for row in report_review.render(build(), context()).splitlines() if "verbosity:" in row]
    assert len(rows) == 1 and rows[0].endswith("verbosity: quiet"), rows


def test_an_overlay_refusal_prints_under_sandbox_limits_not_as_evidence():
    """An overlay refusal is evidence of the *limit*, never of a finding."""
    docket = build()
    entry = item(
        docket, "F1", "the write failed", raised=("Agent1",), evidence="mkdir '/project/.council-scratch/x': Read-only file system"
    )
    entry.markers.append("sandbox_limit")
    text = report_review.render(docket, context())
    section = text[text.index("## Sandbox limits") : text.index("## Open questions")]
    assert "F1" in section and "Read-only file system" in section


def test_an_aborted_run_still_renders_a_report_naming_the_reason():
    docket = build()
    item(docket, "F1", "a finding the run never finished vetting")
    text = report_review.render(docket, context(outcome="aborted", aborted_reason="Agent2: no answer"))
    assert text.startswith("# Code review")
    assert "aborted" in text and "Agent2: no answer" in text
    assert "a finding the run never finished vetting" in text


def test_a_cut_short_run_leads_with_where_it_stopped_in_every_report():
    cut = Interrupted(
        name="SIGINT",
        elapsed=41.2,
        round=2,
        phase="the gap ladder",
        waiting_on=["H1"],
        in_flight=[{"agent": "Agent1", "elapsed": 9.0, "idle": 1.0, "tool_name": "edit", "last_tool": "path=src/app.py"}],
    )

    docket = build()
    item(docket, "F1", "the guard is missing")
    review = report_review.render(docket, context(outcome="aborted", interrupted=cut))
    head = review.split("## Roster")[0]
    assert "## Cut short by SIGINT" in head and "round 2 · the gap ladder" in head
    assert "it was asking you: H1" in head, "what the run wanted from the human is the first thing it says"
    assert "Metic (Agent1)" in head and "`edit`" in head, "the seat mid-answer is named with what it was doing"

    plan = build(mode="plan")
    plan.backing = {"Agent1": "Agent1", "Agent2": "Agent1", "Agent3": "Agent2"}
    text = report_plan.render(plan, context(mode="plan", outcome="aborted", interrupted=cut), converged="Agent1")
    assert "Cut short by SIGINT" in text.split("## Rules for the implementer")[0]
    assert "not settled" in section(text, "Chosen direction"), "a majority a signal cut short is not a chosen direction"

    sparse = minimal_report(reason="interrupted by SIGINT 41.2 s in (phase 0)", context=context(outcome="aborted", interrupted=cut))
    assert "## Cut short by SIGINT" in sparse.split("# Why nothing ran")[0], "a docket with nothing on it still says where it stood"


def test_the_artifacts_section_names_only_what_the_verbosity_kept():
    def bullets(text: str) -> list[str]:
        return [line for line in text.splitlines() if line.startswith("- ")]

    def at(verbosity: int, **sinks) -> list[str]:
        return bullets(report_review.render(build(), context(verbosity=verbosity, **sinks), run_dir="/runs/2026-01-01-app"))

    for verbosity in range(5):
        lines = at(verbosity)
        assert any(line.startswith("- `run.json`") for line in lines) == (verbosity >= 1)
        assert any(line.startswith("- `human_input.json`") for line in lines) == (verbosity >= 2)
        assert any(line.startswith("- `events.jsonl`") for line in lines) == (verbosity >= 3)
        assert not any("agents/" in line for line in lines), "nothing was written under agents/, so no agents/ bullet"
    assert any("verbosity `quiet`" in line for line in at(0)), "quiet says why the run directory holds no more"
    for verbosity in range(5):
        lines = at(verbosity, stderr_bytes=1)
        assert any("stderr.txt" in line for line in lines), "stderr was written, so it is named"
        assert not any("transcripts.jsonl" in line for line in lines), "no stream was written, so no stream bullet"
        assert any("transcripts.jsonl" in line for line in at(verbosity, transcript_bytes=1, stderr_bytes=1)) == (verbosity >= 4)


# --------------------------------------------------------------------------- Plan report


def test_the_plan_report_shows_the_chosen_plan_the_backing_and_the_shrugs():
    docket = build(mode="plan", n=3, goal="ship the migration")
    docket.backing = {"Agent1": "Agent1", "Agent2": "no_preference", "Agent3": "no_preference"}
    docket.agreed_points = [{"point": "the staging", "agents": ["Agent1", "Agent2"]}]
    docket.approaches["Agent1"] = state.Approach(
        agent="Agent1",
        original="land it in two steps",
        stages=[{"state": "the old table is gone", "gate": "the e2e suite", "scope": "src/db", "exceptions": []}],
        rejected_alternatives=["big bang"],
    )
    ctx = context(mode="plan", outcome="consensus", report_name="plan.md", goal="ship the migration")
    text = report_plan.render(docket, ctx)
    assert text.startswith("# Implementation plan")
    assert "rules for the implementer" in text.lower(), "the plan report opens with the rules"
    assert "no_preference" in text.replace("no preference", "no_preference"), "the roster prints the shrug, never 'abstained'"
    assert "abstained" not in text.lower(), "that word belongs to item stances"
    assert "the staging" in text
    record = report_plan.render_record(docket, ctx)
    assert "land it in two steps" in record, "Agent1's plan stands in the record's alternatives"
    assert "big bang" in record, "the rejected alternative stands in the record's alternatives"


def test_the_plan_report_prints_deferred_questions_as_named_assumptions():
    """A deferred question touching the direction is a named assumption."""
    docket = build(mode="plan", n=2)
    docket.backing = {"Agent1": "Agent1", "Agent2": "no_preference"}
    docket.approaches["Agent1"] = state.Approach(agent="Agent1", original="do it")
    escalations.raise_question(
        docket, text="is the old table read by anything else?", asker="chair", item_id=None, blocking=False, round_=1
    )
    text = report_plan.render(docket, context(mode="plan", outcome="round_limit_reached"))
    assert "is the old table read by anything else?" in text
    assert "assumption" in text.lower(), "never dropped, never presented as settled"


def test_the_plan_report_prints_the_split_ask_where_the_direction_is_reported():
    """The council's split belongs beside the direction it could not choose, not among the plan's assumptions."""
    docket = build(mode="plan", n=3)
    docket.backing = {"Agent1": "Agent1", "Agent2": "Agent2", "Agent3": "no_preference"}
    ask = escalations.raise_direction_ask(
        docket, text="which plan do you want?", context="two seats, two orders of work", options=["Agent1: a", "Agent2: b"], round_=2
    )
    text = report_plan.render(docket, context(mode="plan", outcome="needs_human"))
    chosen = text.split("## Chosen direction", 1)[1].split("\n## ", 1)[0]
    assert "which plan do you want?" in chosen and "never answered" in chosen
    assumptions = text.split("## Assumptions", 1)[1].split("\n## ", 1)[0]
    assert ask.id not in assumptions, "the split the human was asked about is not printed as a guess the council made"


def test_the_plan_report_carries_no_review_only_sections():
    docket = build(mode="plan")
    text = report_plan.render(docket, context(mode="plan"))
    assert "## Consensus findings" not in text
    assert "Decision index" in text


def test_the_plan_surface_uses_no_record_heading():
    """`settled_surface` cuts a re-read plan at the first record heading, so the surface a run
    re-reads must not wear one: its index and folded ids would be cut off with the debate."""
    docket = build(mode="plan")
    text = report_plan.render(docket, context(mode="plan"))
    for heading in RECORD_HEADINGS:
        assert heading not in text, f"{heading} in the surface would be cut off when the plan is re-read"


def test_the_plan_report_does_not_ask_a_human_that_is_not_on_the_run():
    """`human = none`: the split is recorded, not asked — the report says so, and never says the human was asked."""
    docket = build(mode="plan", n=3)
    docket.human = "none"
    docket.backing = {"Agent1": "Agent1", "Agent2": "Agent2", "Agent3": "no_preference"}
    escalations.raise_direction_ask(
        docket, text="which plan do you want?", context="two seats, two orders of work", options=["Agent1: a", "Agent2: b"], round_=2
    )
    text = report_plan.render(docket, context(mode="plan", outcome="round_limit_reached", human="none"))
    chosen = text.split("## Chosen direction", 1)[1].split("\n## ", 1)[0]
    assert "no human" in chosen, "the run's posture is the report's premise"
    assert "the human was asked" not in text


# --------------------------------------------------------------------------- the digest's one-line preview


def test_a_wrapped_command_previews_as_the_command_and_not_its_cd():
    assert preview.collapse_cd("cd /srv/app && make test") == "make test"
    assert preview.collapse_cd("cd /srv/app; make") == "make"
    assert preview.collapse_cd("make test") == "make test", "a command with no cd is left exactly as it came"
    assert preview.preview({"command": "cd /srv/app && make test"}, project="/srv/app", tool_name="bash") == "make test"
    assert preview.preview({"command": "make test"}, project="/srv/app", tool_name="exec") == "make test"


def test_a_preview_names_the_argument_that_matters_relative_to_the_project():
    assert preview.preview({"path": "/srv/app/src/main.py", "offset": 10}, project="/srv/app") == "path=src/main.py"
    assert preview.preview({"pattern": "tenant"}, project="") == "pattern=tenant"
    assert preview.preview("free-form argument", project="") == "free-form argument"


def test_a_long_preview_keeps_both_ends_because_the_tail_is_the_part_that_bites():
    command = "npm test " + "x" * 2000
    shown = preview.preview({"command": command}, project="", tool_name="bash", limit=60)
    base, sep, marker = shown.rpartition(" (")
    assert sep, "a cut preview says it is cut"
    assert base.startswith("npm test xxxx"), "the head still says what was run"
    assert base.endswith("xxxx") and "…" in base, "the tail survives, so a long target is still readable"
    assert len(base) <= 60
    assert marker == "2.0KB total)", "the cut command carries its full length, so a long test is legible at a glance"


def test_a_preview_without_a_limit_is_the_whole_call():
    command = "npm test " + "x" * 2000
    assert preview.preview({"command": command}, project="", tool_name="bash", limit=None) == command


# --------------------------------------------------------------------------- the note ledger


def noted(docket, text, by="Agent1", round_=1, item_id=None, kind="info"):
    from mech_council.deliberation import notes

    note, _updated = notes.raise_note(docket, by=by, text=text, item_id=item_id, round_=round_, kind=kind)
    return note


def test_the_docket_shows_peers_the_notes_they_left_for_the_human():
    docket = build()
    noted(docket, "retention is a contract, not a config choice", by="Agent2", item_id="F1")
    for viewer in ("Agent1", "Agent2"):
        body = section(docket_render.render(docket, viewer), "Notes for the human")
        assert "retention is a contract" in body and "on F1" in body, "every seat sees the note and what it is about"


def test_a_folded_note_reads_once_and_names_the_other_seat_that_said_it():
    from mech_council.deliberation import notes

    docket = build()
    noted(docket, "retention is a contract", by="Agent1")
    noted(docket, "retention is a contract", by="Agent2")
    notes.merge_notes(docket, groups=[{"canonical": "N1", "duplicates": ["N2"]}], round_=0)
    body = section(docket_render.render(docket, "Agent3"), "Notes for the human")
    assert body.count("retention is a contract") == 1, "the fold keeps the note from reading twice"
    assert "also noted by Agent2" in body, "the other seat's note is recorded beside the survivor"
    ledger = section(report_review.render(docket, context()), "Notes for the human")
    assert "N1" in ledger and "N2" not in ledger and "also noted by" in ledger, "the report ledger keeps one entry, named with the other"


def test_a_fold_keeps_the_correction_that_supersedes_its_predecessor():
    """A later correction that corrects an earlier one: the chair names the later canonical, and it is the one that stands."""
    from mech_council.deliberation import notes

    docket = build()
    noted(docket, "F1: the wait is 300 s", by="Agent1", item_id="F1", kind="correction")
    noted(docket, "F1: my 300 s is wrong: the wait is 600 s", by="Agent2", item_id="F1", kind="correction")
    notes.merge_notes(docket, groups=[{"canonical": "N2", "duplicates": ["N1"]}], round_=0)
    body = section(docket_render.render(docket, "Agent3"), "Notes for the human")
    assert "the wait is 600 s" in body and "the wait is 300 s" not in body, "the human reads the correction that stands"
    assert "also noted by" not in body, "the superseded seat asserted what the correction replaces, so it is not credited with it"
    assert "N1" not in body, "the superseded correction is folded away, not printed"


def test_a_retracted_note_leaves_the_docket_a_seat_reads():
    from mech_council.deliberation import notes

    docket = build()
    noted(docket, "retention is a contract")
    notes.retract_note(docket, nid="N1", agent="Agent1", round_=2)
    assert section(docket_render.render(docket, "Agent2"), "Notes for the human") == ""


def test_the_docket_prints_the_notes_that_are_still_news_and_leaves_the_old_ones_to_the_report():
    docket = build()
    noted(docket, "the old one", round_=1)
    noted(docket, "the fresh one", by="Agent2", round_=10)
    docket.round = 10
    body = section(docket_render.render(docket, "Agent1"), "Notes for the human")
    assert "the fresh one" in body and "the old one" not in body


def test_the_review_report_keeps_a_retracted_note_the_human_was_shown():
    from mech_council.deliberation import notes

    docket = build()
    noted(docket, "retention is a contract, not a config choice", item_id="F1")
    noted(docket, "and the lease renews in march", by="Agent2")
    notes.mark_shown(notes.unshown(docket), 0)
    notes.retract_note(docket, nid="N2", agent="Agent2", round_=3, reason="wrong clause")
    body = section(report_review.render(docket, context()), "Notes for the human")
    assert "N1" in body and "F1" in body and "round 0" in body, "what the human already read says which round showed it"
    assert "retracted" in body and "wrong clause" in body
    assert "retention is a contract" in body, "the report is the whole ledger the checkpoint showed once"


def test_a_note_no_checkpoint_showed_still_reaches_the_report():
    docket = build()
    noted(docket, "retention is a contract, not a config choice")
    body = section(report_plan.render_record(docket, context()), "Notes for the human")
    assert "N1" in body and "retention is a contract" in body, "the report holds the ledger, shown or not"


def test_a_note_about_a_finding_prints_under_the_finding_not_the_flat_ledger():
    docket = build()
    entry = item(docket, "F1", "the cache ignores tenants")
    entry.disposition, entry.closed_round = state.AGREED, 1
    noted(docket, "the fix should extend the conditional write", by="Agent2", item_id="F1")
    noted(docket, "the lease renews in march", by="Agent3")
    text = report_review.render(docket, context())
    finding = section(text, "Consensus findings (1)")
    assert "N1" in finding and "the fix should extend the conditional write" in finding, "the note prints with its finding"
    body = section(text, "Notes for the human")
    assert "the lease renews in march" in body, "an item-agnostic note stays in the flat ledger"
    assert "the fix should extend the conditional write" not in body, "a filed note leaves the flat ledger"


def test_a_note_whose_item_is_not_on_the_docket_stays_in_the_flat_ledger():
    docket = build()
    noted(docket, "the fix should extend the conditional write", by="Agent2", item_id="F9")
    body = section(report_review.render(docket, context()), "Notes for the human")
    assert "N1" in body and "F9" in body, "a dangling link cannot lose the note from the report"


def test_a_correction_prints_marked_under_the_finding_it_corrects():
    docket = build()
    entry = item(docket, "F1", "the cache ignores tenants", detail="the read path skips the tenant key")
    entry.disposition, entry.closed_round = state.AGREED, 1
    noted(docket, "F1: the mechanism is a race in the writer, not the read path", by="Agent2", item_id="F1", kind="correction")
    noted(docket, "the lease renews in march", by="Agent3", item_id="F1")
    finding = section(report_review.render(docket, context()), "Consensus findings (1)")
    assert "correction, Senior" in finding, "the tag marks the note that supersedes the finding's own text"
    assert "[corrected: N1]" in finding, "the finding's heading points at the correction of its own text"
    assert finding.count("correction") == 1, "an ordinary filed note carries no such tag"
    assert "[correction]" in section(docket_render.render(docket, "Agent1"), "Notes for the human"), "the seats read the tag too"


def test_the_heading_points_at_every_standing_correction_and_only_those():
    docket = build()
    entry = item(docket, "F1", "the cache ignores tenants")
    entry.disposition, entry.closed_round = state.AGREED, 1
    noted(docket, "F1: the mechanism is a race in the writer, not the read path", by="Agent2", item_id="F1", kind="correction")
    noted(docket, "F1: and the guard belongs in the save, not the load", by="Agent3", item_id="F1", kind="correction")
    noted(docket, "the lease renews in march", by="Agent1", item_id="F1")
    finding = section(report_review.render(docket, context()), "Consensus findings (1)")
    assert "[corrected: N1, N2]" in finding, "every standing correction is named beside the item's own text"
    plan = build(mode="plan")
    item(plan, "T1", "the cache ignores tenants")
    noted(plan, "T1: the mechanism is a race in the writer, not the read path", by="Agent2", item_id="T1", kind="correction")
    points = section(report_plan.render_record(plan, context()), "Decision points (1)")
    assert "[corrected: N1]" in points, "the plan report points its decision points the same way"
    index = section(report_plan.render(plan, context()), "Decision index (1)")
    assert "[corrected: N1]" in index, "the plan surface's decision index points at it too"
    assert "the mechanism is a race in the writer" in index, "the surface prints the correction it points at"


def test_a_retracted_correction_gives_the_finding_no_pointer():
    from mech_council.deliberation import notes

    docket = build()
    entry = item(docket, "F1", "the cache ignores tenants")
    entry.disposition, entry.closed_round = state.AGREED, 1
    noted(docket, "F1: the mechanism is a race in the writer, not the read path", by="Agent2", item_id="F1", kind="correction")
    notes.mark_shown(notes.unshown(docket), 0)
    notes.retract_note(docket, nid="N1", agent="Agent2", round_=2, reason="the read path is the race")
    finding = section(report_review.render(docket, context()), "Consensus findings (1)")
    assert "[corrected:" not in finding, "a withdrawn correction is not a pointer"
    assert "retracted in round 2" in finding, "but the retraction still prints with the item"


def test_the_plan_report_files_notes_under_their_item_not_the_flat_ledger():
    docket = build()
    item(docket, "T1", "the cache ignores tenants")
    noted(docket, "the fix should extend the conditional write", by="Agent2", item_id="T1")
    text = report_plan.render_record(docket, context())
    points = section(text, "Decision points (1)")
    assert "the fix should extend the conditional write" in points, "a note about an item prints with that item"
    body = section(text, "Notes for the human (0)")
    assert "the fix should extend the conditional write" not in body, "a filed note leaves the flat ledger"
    assert "1 filed" in body, "the ledger says where the filed notes went"


def test_the_fix_report_files_notes_under_its_findings_and_keeps_the_rest():
    docket = build()
    item(docket, "F1", "the value is wrong")
    item(docket, "V1", "the verify pass found a smell")
    noted(docket, "the gate re-run is the real proof", by="Agent1", item_id="F1")
    noted(docket, "the smell needs no action", by="Agent2", item_id="V1")
    docket.execution = state.Execution(
        source={"how": "file", "path": "report.json"},
        findings=[
            state.FindingRecord(
                index=1, finding_id="F1", severity="blocker", claim="the value is wrong", status="fixed", changed=["src/mod.py"]
            )
        ],
    )
    text = report_fix.render(docket, context())
    finding = section(text, "Findings")
    assert "the gate re-run is the real proof" in finding, "a note on a run finding prints with the finding"
    body = section(text, "Notes for the human (1)")
    assert "the smell needs no action" in body and "on V1" in body, "a note on an item the report does not print stays in the ledger"
    assert "the gate re-run is the real proof" not in body, "a filed note leaves the flat ledger"


def test_the_diffstat_stat_line_strips_the_bar_and_drops_the_summary_line():
    lines = [" src/foo.py | 12 ++++++------", " src/bar.py |  4 ++--", " 2 files changed, 8 insertions(+), 8 deletions(-)"]
    assert [report_implement._stat_line(line) for line in lines] == ["src/foo.py | 12", "src/bar.py | 4", ""]
    # a file whose name carries a pipe still keeps its count, and a binary line has no bar to strip
    assert report_implement._stat_line(" src/a | b.py | 3 ++- ") == "src/a | b.py | 3"
    assert report_implement._stat_line(" src/img.png | Bin 1234 -> 5678 bytes") == "src/img.png | Bin 1234 -> 5678 bytes"
    # a blank line is not a file line: it comes back empty rather than raising
    assert report_implement._stat_line("") == "" and report_implement._stat_line("   ") == ""


def test_a_broken_report_renderer_fails_the_run_at_import():
    """A run that cannot import its renderers refuses at start, not after the report step is spent."""
    import importlib
    import importlib.abc
    import sys

    import pytest

    class _Missing(importlib.abc.MetaPathFinder):
        def find_spec(self, fullname, path=None, target=None):
            if fullname == "mech_council.render.report_fix":
                raise ImportError("cannot import name 'report_fix' from 'mech_council.render'")
            return None

    finder = _Missing()
    saved = {name: mod for name, mod in sys.modules.items() if name.startswith("mech_council")}
    for name in saved:
        del sys.modules[name]
    sys.meta_path.insert(0, finder)
    try:
        with pytest.raises(ImportError, match="cannot import name 'report_fix'"):
            importlib.import_module("mech_council.run")
    finally:
        sys.meta_path.remove(finder)
        for name in [name for name in sys.modules if name.startswith("mech_council")]:
            del sys.modules[name]
        sys.modules.update(saved)
