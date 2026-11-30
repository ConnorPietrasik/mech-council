from __future__ import annotations

from dataclasses import dataclass, field

from ..extraction import parse_phase0, parse_verdict
from ..modes.base import adapter_for
from . import gaps as gap_rules
from .dispositions import MAX_REOPENS, closure_pass, derive
from .escalations import (
    HELD_BACK,
    NO_HUMAN,
    UNBACKED,
    answer_by_seat,
    ask_to_stop,
    challenges,
    demote,
    drop_ask,
    effective_class,
    held_back,
    insist,
    merge_asks,
    moot_item_asks,
    raise_direction_ask,
    raise_question,
    record_stance,
    refresh_question,
    release_stops,
    retire,
    retract,
    second,
    settlements,
    showable,
    stop_for,
)
from .notes import item_named, item_notes, mark_shown, merge_notes, raise_note, retract_note, unshown
from .stalemate import signature, stalemate
from .state import (
    ABSTAIN,
    ANSWERED,
    ASKED,
    CHAIR_ID,
    CONVERGED_PARKED,
    DECLINED,
    DISAGREE,
    GO,
    MAX_FIELD_CHARS,
    NEEDS_HUMAN,
    QA,
    ROUND_LIMIT,
    SKIPPED,
    SPLIT,
    STALEMATE,
    STANDING,
    WAITING,
    Approach,
    Docket,
    Item,
    RoundRecord,
    Stance,
    normalize_text,
    one_line,
)
from .termination import evaluate, park_reason, parked_items


@dataclass
class RawAsk:
    text: str | None = None
    failure: str | None = None  # the ask failed terminally; the loop turns it into an `Abort`
    rejected: bool = False  # it arrived and lenient extraction refused it
    data: object = None  # the final text's parsed extraction, when the ask produced one


@dataclass
class CheckpointOutcome:
    answers: dict[str, str] = field(default_factory=dict)
    # the option number the human typed, when the answer was one of the offered lines
    answer_options: dict[str, int] = field(default_factory=dict)
    skipped: list[str] = field(default_factory=list)
    waited: bool = False
    recommendations: dict[str, str] = field(default_factory=dict)

    @property
    def any_answer(self) -> bool:
        return bool(self.answers)


class Abort(Exception):
    def __init__(self, reason: str, *, member: str = "", round_: int = 0) -> None:
        super().__init__(reason)
        self.reason, self.member = reason, member
        self.round = round_


class Engine:
    def __init__(
        self,
        docket: Docket,
        port,
        *,
        goal: str | None = None,
        project: str = "",
        emit=None,
        brief=None,
        max_rounds: int = 10,
        grace_rounds: int = 1,
        names: dict[str, str] | None = None,
        consolidate_park: bool = True,
    ) -> None:
        self.docket = docket
        self.port = port
        self.adapter = adapter_for(docket.mode)
        self.goal = goal
        self.project = project
        self.emit = emit or (lambda name, **fields: None)
        self.brief = brief
        self.names = names or {}
        self.previous_signature: tuple | None = None
        self.checkpoint_moved = False
        self.shown: dict[str, list[str]] = {}
        self.pending_folds: list[str] = []  # ids the chair's last plan still owes a fold on
        self.asks_used: dict[str, int] = {}
        self.answers: dict[str, str] = {}
        self._next_item = 1
        self.phase0_counts: dict[str, int] = {}
        self._phase0_summary: dict[str, str] = {}
        self._class_of: dict[str, str] = {}
        self._camps_seen: tuple[tuple[str, ...], ...] | None = None
        self._camps_held = 0
        self._ceiling = max_rounds
        self._grace_left = max(0, grace_rounds)  # how many rounds past the ceiling an answer may buy in total
        self._consolidate_park = consolidate_park  # False for a phase docket of a build run: its park reports nowhere
        self._peer_pass_done = False
        self._folded_asks: tuple | None = None  # the open asks the chair last read, so an unchanged set is not folded twice
        self._asked_of_human: set[str] = set()  # asks a waiting checkpoint actually put in front of the human
        self._insists: list[tuple[str, str, int]] = []  # (seat, ask id, round): read once every answer of the pass landed
        self._stale = False
        self._round_prompt: dict[str, str] = {}  # seat → its last round prompt: the context a fragment pass re-asks after a restart

    def new_id(self) -> str:
        while f"{self.adapter.id_prefix}{self._next_item}" in self.docket.items:
            self._next_item += 1
        item_id = f"{self.adapter.id_prefix}{self._next_item}"
        self._next_item += 1
        return item_id

    def phase(self, where: str) -> None:
        """Where the run had reached, written as it happens."""
        self.docket.phase = where

    def add_item(self, entry: dict, raiser: str, round_: int) -> Item:
        item = Item(
            id=self.new_id(),
            claim=one_line(entry.get("claim", ""))[:MAX_FIELD_CHARS],
            detail=one_line(entry.get("detail", ""))[:MAX_FIELD_CHARS],
            evidence=one_line(entry.get("evidence", ""))[:MAX_FIELD_CHARS],
            severity=entry.get("severity", "minor"),
            raised_by=[raiser],
            opened_round=round_,
        )
        return self.docket.add_item(item)

    async def phase0(self) -> list[str]:
        assert self.brief is not None
        self.phase("phase 0")
        message = self.brief.phase0(mode=self.docket.mode, goal=self.goal, project=self.project)
        batch = [(agent, message) for agent in self.docket.roster]
        self.emit("phase0_start", seats=len(batch))
        results = await self.port.ask_seats(batch, round_=0, phase="phase0", classify_unusable=True)
        valid: list[str] = []
        for agent in self.docket.roster:
            result = results.get(agent) or RawAsk(failure="no answer")
            if result.failure:
                raise Abort(result.failure, member=agent, round_=0)
            parsed = parse_phase0(result.text or "", mode=self.docket.mode)
            if parsed.invalid or parsed.errors:
                self.emit("phase0_rejected", member=agent, reason="; ".join(parsed.errors) or "no JSON object")
                continue
            valid.append(agent)
            if self.docket.mode == "plan":
                plan = parsed.data.get("plan") or {}
                self.phase0_counts[agent] = 1
                self.docket.phase0_counts[agent] = 1
                self.docket.approaches[agent] = Approach(
                    agent=agent,
                    original=plan.get("text", ""),
                    stages=plan.get("stages") or [],
                    rejected_alternatives=plan.get("rejected_alternatives") or [],
                    risks=plan.get("risks") or [],
                    constraints=plan.get("constraints") or [],
                )
            else:
                findings = parsed.data.get("findings") or []
                self.phase0_counts[agent] = len(findings)
                self.docket.phase0_counts[agent] = len(findings)
                for entry in findings:
                    self.add_item(entry, agent, 0)
            for question in parsed.data.get("open_questions") or []:
                raise_question(self.docket, text=question, asker=agent, item_id=None, round_=0)
            for entry in parsed.data.get("human_input") or []:
                if entry.get("question"):
                    question, _ = raise_question(
                        self.docket,
                        text=entry["question"],
                        asker=agent,
                        item_id=None,
                        round_=0,
                        context=entry.get("context", ""),
                        options=entry.get("options"),
                    )
                    if entry.get("blocking") and ask_to_stop(self.docket, question, agent):
                        self.emit("question_stop_requested", id=question.id, seat=agent, holders=list(question.blocked_by), round=0)
            self._notes(parsed.data.get("notes") or [], agent, 0)
            self._phase0_summary[agent] = parsed.data.get("summary", "")
        if len(valid) < 2:
            raise Abort(
                f"phase 0 returned {len(valid)} valid {self.adapter.phase0_schema} message(s); fewer than 2 is not a council", round_=0
            )
        self.emit("phase0_done", valid=len(valid), items=len(self.docket.order))
        return valid

    async def publish_review(self) -> None:
        self.phase("the chair's merge")
        if not self.docket.order:
            self.emit("chair_merge_skipped", reason="nothing to merge")
            return
        await self._merge_pass(round_=0, ids=list(self.docket.order))

    async def publish_plan(self) -> None:
        self.phase("the chair's comparison")
        listing = self._approach_listing()
        comparison = await self.port.chair_compare(listing, round_=0)
        self.docket.agreed_points = comparison.get("agreed") or []
        for conflict in comparison.get("conflicts") or []:
            item = Item(
                id=self.new_id(),
                claim=one_line(conflict.get("claim", ""))[:MAX_FIELD_CHARS],
                detail="; ".join(f"{p.get('agent')}: {p.get('claim')}" for p in conflict.get("positions") or []),
                severity="major",
                raised_by=[CHAIR_ID],
                opened_round=0,
            )
            self.docket.add_item(item)
        for gap_text in comparison.get("uncovered") or []:
            self.docket.add_item(Item(id=self.new_id(), claim=one_line(gap_text)[:MAX_FIELD_CHARS], raised_by=[CHAIR_ID], opened_round=0))
        self.emit(
            "chair_compare",
            agreed=len(self.docket.agreed_points),
            conflicts=len(comparison.get("conflicts") or []),
            uncovered=len(comparison.get("uncovered") or []),
        )
        # conflicts open in round 0, so the rounds' fresh-item pass can never offer them
        if self.docket.order:
            self.phase("the chair's merge")
            await self._merge_pass(round_=0, ids=list(self.docket.order))

    def _approach_listing(self) -> str:
        blocks = []
        for agent in self.docket.roster:
            approach = self.docket.approaches.get(agent)
            if approach is None:
                continue
            stages = " → ".join(_stage_name(stage) for stage in approach.stages)
            blocks.append(f"### {agent}\n\n{approach.original}" + (f"\n\nStages: {stages}" if stages else ""))
        return "\n\n".join(blocks)

    async def _direction_ask(self, round_: int) -> None:
        from ..render.text import direction_label

        if self.docket.mode != "plan" or self.docket.direction_ask() is not None:
            return
        camps = self.docket.camps()
        if len(camps) < 2 or camps != self._camps_seen:
            self._camps_seen, self._camps_held = camps, 1 if camps else 0
            return
        self._camps_held += 1
        if not self._stale and self._camps_held < _SPLIT_ROUNDS and round_ < self._ceiling:
            return
        split = self.docket.directions()
        held = ", ".join(direction_label(token, self.names) for token in split)
        self.phase("the chair wording the council's split")
        wording = await self._direction_wording(split, round_)
        question = raise_direction_ask(
            self.docket,
            text=wording.get("question") or "The seats will not converge on one direction: which do you want?",
            context=wording.get("context") or f"{self._camps_held} rounds: {held} still standing, no camp changed.",
            options=[self.direction_option(token) for token in split],
            round_=round_,
        )
        self._recheck_class(question, round_)
        self.emit(
            "direction_ask",
            id=question.id,
            directions=list(split),
            round=round_,
            camps_held=self._camps_held,
            phrased_by="chair" if wording.get("question") else "docket",
        )

    async def _direction_wording(self, split: tuple[str, ...], round_: int) -> dict:
        try:
            wording = await self.port.chair_direction(self._split_listing(split), round_=round_)
        except Abort as failure:
            self.emit("chair_direction_unreadable", round=round_, reason=str(failure))
            return {}
        return {key: one_line(str(wording.get(key) or ""))[:MAX_FIELD_CHARS] for key in ("question", "context")}

    def _split_listing(self, split: tuple[str, ...]) -> str:
        blocks = []
        for token in split:
            lines = [f"### {token}"]
            for agent in self.docket.roster:
                if self.docket.direction_origin(agent) != token:
                    continue
                approach = self.docket.approaches.get(agent)
                artifact = approach.artifact() if approach else {}
                text = _plan_text(artifact) or "(no plan text)"
                lines.append(f"- {agent}, backing `{artifact.get('name') or 'the original plan'}`:\n{text}")
            blocks.append("\n\n".join(lines))
        return "\n\n".join(blocks)

    def _direction_plan(self, token: str) -> dict:
        # a direction is the seat whose plan it is, so its plan text is that seat's own latest plan
        approach = self.docket.approaches.get(token)
        return approach.artifact() if approach else {}

    def direction_plan(self, token: str) -> dict:
        """The adopted direction's plan, as the implement run reads it: text and its gated stages."""
        return self._direction_plan(token)

    def plan_text(self, token: str) -> str:
        return _plan_text(self._direction_plan(token))

    def direction_option(self, token: str) -> str:
        plan = self._direction_plan(token)
        states = [_menu_line(state) for state in _stage_states(plan)]
        tail = " → ".join(states[:_MENU_STAGES]) + (" → …" if len(states) > _MENU_STAGES else "")
        claim = _menu_line(plan.get("text") or "")
        if claim:
            return f"{token}: {claim}" + (f" → {tail}" if tail else "")
        return f"{token}: {tail}" if tail else token

    async def run_round(self, round_: int) -> None:
        self.docket.round = round_
        await self._listen(round_)
        self.asks_used = {}
        self.phase("verdicts")
        self.shown = {agent: [item.id for item in self.docket.open_items()] for agent in self.docket.roster}
        batch = []
        for agent in self.docket.roster:
            docket_text = self.brief.docket(self.docket, agent)
            prompt = self.brief.round(
                mode=self.docket.mode,
                goal=self.goal,
                project=self.project,
                me=agent,
                docket=docket_text,
                phase0_summary=self._phase0_summary.get(agent, ""),
            )
            self._round_prompt[agent] = prompt
            batch.append((agent, prompt))
        results = await self.port.ask_seats(batch, round_=round_)
        rejected: list[str] = []
        for agent in self.docket.roster:
            result = results.get(agent) or RawAsk(failure="no answer")
            if result.failure:
                raise Abort(result.failure, member=agent, round_=round_)
            if result.rejected:
                rejected.append(agent)
                continue
            self._apply_verdict(agent, result.text or "", round_)
        await self._merge_new_items(round_)
        self.phase("the gap ladder")
        await self._gap_ladder(round_, rejected)
        self.phase("the challenge pass")
        await self._challenge_pass(round_)
        self._read_insists(seen=round_ - 1)
        await self._merge_asks(round_)
        self._closure(round_)
        self._summarize(round_)
        current = signature(self.docket)
        self._stale = stalemate(self.docket, current, self.previous_signature, False)
        self.previous_signature = current

    def _apply_verdict(self, agent: str, text: str, round_: int) -> None:
        known = set(self.docket.items) | set(self.docket.item_aliases)
        parsed = parse_verdict(text, mode=self.docket.mode, me=agent, known_items=known)
        data = parsed.data
        for raw_id in data.get("unknown_items") or []:
            self.emit("verdict_unknown_findings", member=agent, id=raw_id, round=round_)
        for position in data.get("positions") or []:
            item = self.docket.items.get(self.docket.resolve_item(position["item"]))
            if item is None:
                continue
            self._stance(
                item_id=item.id,
                agent=agent,
                stance=position["stance"],
                note=position.get("note", ""),
                evidence=position.get("evidence", ""),
                round_=round_,
            )
        for entry in data.get("new_items") or []:
            self.add_item(entry, agent, round_)
        self._answers(data.get("answers") or [], agent, round_)
        self._questions(data.get("questions") or [], agent, round_)
        self._human_input(data.get("human_input") or [], agent, round_)
        # before the raises: a retraction cannot name an id this reply creates
        self._retract_notes(data.get("retract_note") or [], agent, round_)
        self._notes(data.get("notes") or [], agent, round_)
        self._apply_asks(agent, data, round_)
        for question in data.get("open_questions") or []:
            raise_question(self.docket, text=question, asker=agent, item_id=None, round_=round_)
        if self.docket.mode == "plan":
            self._apply_plan_fields(agent, data, round_)
        if data.get("signoff"):
            self.docket.signoffs[agent] = round_

    def _apply_asks(self, agent: str, data: dict, round_: int) -> None:
        """A verdict's dispositions of the asks: back one, answer one, drop one."""
        for qid in data.get("second") or []:
            question, reason = second(self.docket, qid=qid, agent=agent, round_=round_)
            if question is None or reason:
                self.emit("verdict_ask_refused", member=agent, id=qid, field="second", round=round_, reason=reason or "no such question")
                continue
            if showable(self.docket, question):
                self.emit("question_seconded", id=question.id, seat=agent, askers=list(question.askers), round=round_)
                self._recheck_class(question, round_)
                continue
            self.emit(
                "question_seconded_but_held_back",
                id=question.id,
                seat=agent,
                askers=list(question.askers),
                held=held_back(self.docket, question),
                answered_by=sorted(settlements(question)),
                round=round_,
            )
        for qid in data.get("blocking_for") or []:
            question, reason, stopped = stop_for(self.docket, qid=qid, agent=agent, round_=round_)
            if question is None or reason:
                self.emit(
                    "verdict_ask_refused", member=agent, id=qid, field="blocking_for", round=round_, reason=reason or "no such question"
                )
                continue
            if stopped:
                self.emit("question_stop_requested", id=question.id, seat=agent, holders=list(question.blocked_by), round=round_)
            self._recheck_class(question, round_)
        for entry in data.get("answer_question") or []:
            question, reason = answer_by_seat(self.docket, qid=entry["id"], agent=agent, text=entry["text"], round_=round_)
            if question is None or reason:
                self.emit("verdict_ask_refused", member=agent, id=entry["id"], field="answer_question", round=round_, reason=reason)
                continue
            self.emit("question_answered_by_seat", id=question.id, seat=agent, round=round_)
            self._recheck_class(question, round_)
        for qid in data.get("retract") or []:
            question, reason = retract(self.docket, qid=qid, agent=agent, round_=round_)
            if question is None or reason:
                self.emit("verdict_ask_refused", member=agent, id=qid, field="retract", round=round_, reason=reason)
                continue
            self.emit(
                "question_retracted",
                id=question.id,
                seat=agent,
                round=round_,
                state=question.state,
                still_asking=list(question.askers),
            )
            if question.item_id:
                # only a stance lets go of an item, and retract is not one
                for one in self.docket.questions_for_item(question.item_id):
                    self._recheck_class(one, round_)
            else:
                self._recheck_class(question, round_)
        for qid in data.get("insist") or []:
            # queued: an insistence reads the docket once every answer this pass carries has landed
            self._insists.append((agent, qid, round_))

    def _read_insists(self, *, seen: int) -> None:
        """Read the insists a pass queued, once every answer it carries is on the docket.

        `seen` is the latest round of peer answers those seats were shown: the last pass shows them the answers
        it carries, a round does not show them its own.
        """
        pending, self._insists = self._insists, []
        for agent, qid, round_ in pending:
            question, reason = insist(self.docket, qid=qid, agent=agent, round_=round_, seen=seen)
            if question is None or reason:
                self.emit("verdict_ask_refused", member=agent, id=qid, field="insist", round=round_, reason=reason or "no such question")
                continue
            self.emit("question_insisted", id=question.id, seat=agent, round=round_)
            self._recheck_class(question, round_)

    def _apply_plan_fields(self, agent: str, data: dict, round_: int) -> None:
        revised = data.get("revised_plan")
        if revised:
            approach = self.docket.approaches.get(agent) or Approach(agent=agent)
            self.docket.approaches[agent] = approach
            approach.revisions.append(
                {
                    "name": revised.get("name") or f"{agent}-{round_}",
                    "round": round_,
                    "text": revised.get("text", ""),
                    "stages": revised.get("stages") or [],
                }
            )
        token = data.get("backing")
        if token:
            self.docket.backing[agent] = token
        else:
            self.emit("verdict_missing_backing", member=agent, round=round_, reason="the verdict named no backing")

    def _answers(self, entries: list[dict], agent: str, round_: int) -> None:
        for entry in entries:
            target = entry.get("to") or ""
            said = (entry.get("question") or "").strip()
            qa = self.docket.qa.get(said.lstrip("#").upper())
            if qa is None:
                qa, open_ids = self._match_open_answer(agent, target, said)
                if qa is None:
                    self.emit("qa_answer_unmatched", member=agent, question=said, round=round_, candidates=open_ids)
                    continue
            if qa.to != agent:
                # only the seat the question was put to may answer it
                self.emit("qa_answer_not_addressed", member=agent, question=qa.id, asked_of=qa.to, round=round_)
                continue
            qa.answer = one_line(entry.get("text") or entry.get("answer") or "")

    def _match_open_answer(self, agent: str, target: str, said: str) -> tuple[QA | None, list[str]]:
        """An answer without a q-id: the open question it names, or the one it can only be.

        Several open and no name: refuse with the candidates — a guess is how a wrong answer lands
        under the wrong question.
        """
        open_qa = [qa for qa in self.docket.qa.values() if qa.to == agent and not qa.answer and (not target or qa.asker == target)]
        if len(open_qa) == 1:
            return open_qa[0], []
        if said:
            hits = [qa for qa in open_qa if normalize_text(qa.text) == normalize_text(said)]
            if len(hits) == 1:
                return hits[0], []
        return None, [qa.id for qa in open_qa]

    def _questions(self, entries: list[dict], agent: str, round_: int) -> None:
        for entry in entries:
            target = entry.get("to") or ""
            if target not in self.docket.roster:
                self.emit("qa_question_unmatched", member=agent, to=target, round=round_)
                continue
            qa = QA(
                id=f"Q{self.docket.next_qa}",
                asker=agent,
                to=target,
                text=one_line(entry.get("text") or entry.get("question") or ""),
                round=round_,
            )
            self.docket.next_qa += 1
            self.docket.qa[qa.id] = qa
            self.docket.qa_order.append(qa.id)

    def _notes(self, entries: list[dict], asker: str, round_: int) -> None:
        """Phase 0 shows no docket, so a note's item reference is dropped as a guess. Otherwise a note that opens
        with an item id files under it, and an unknown id drops the link, keeping the note."""
        for entry in entries:
            item_id = entry.get("item")
            if round_ == 0:
                named = item_id or item_named(entry["text"], self.docket)
                if named:
                    self.emit(
                        "verdict_unknown_findings",
                        member=asker,
                        id=named,
                        round=round_,
                        reason="phase 0 shows no docket, so a note cannot name an item",
                    )
                item_id = None
            else:
                if item_id:
                    item_id = self.docket.resolve_item(item_id)
                if item_id and item_id not in self.docket.items:
                    self.emit("verdict_unknown_findings", member=asker, id=item_id, round=round_, reason="a note named an unknown item")
                    item_id = None
                if item_id is None:
                    item_id = item_named(entry["text"], self.docket)
            note, updated = raise_note(
                self.docket, by=asker, text=entry["text"], item_id=item_id, round_=round_, kind=entry.get("kind", "info")
            )
            self.emit(
                "note_updated" if updated else "note_raised",
                id=note.id,
                seat=asker,
                item=note.item_id,
                round=round_,
                chars=len(note.text),
            )

    def _retract_notes(self, entries: list[dict], asker: str, round_: int) -> None:
        for entry in entries:
            nid, why = entry["id"], entry["reason"]
            note, refusal = retract_note(self.docket, nid=nid, agent=asker, round_=round_, reason=why)
            if note is None or refusal:
                self.emit("note_retract_refused", member=asker, id=nid, round=round_, reason=refusal or "no standing note with that id")
                continue
            self.emit("note_retracted", id=nid, seat=asker, round=round_, shown=note.shown_round is not None, reason=why)

    def _human_input(self, entries: list[dict], asker: str, round_: int) -> None:
        for entry in entries:
            item_id = entry.get("item")
            if item_id:
                item_id = self.docket.resolve_item(item_id)
            if item_id and item_id not in self.docket.items:
                self.emit(
                    "verdict_unknown_findings", member=asker, id=item_id, round=round_, reason="a human_input entry named an unknown item"
                )
                item_id = None
            if item_id and self.docket.items[item_id].closed:
                item = self.docket.items[item_id]
                if item.disposition == SPLIT:
                    hint = "the recorded split stands, no stance reopens it"
                elif item.reopen_count >= MAX_REOPENS:
                    hint = f"it was already reopened {item.reopen_count} times, the closure stands"
                else:
                    hint = "or stance the item again to reopen it"
                self.emit(
                    "verdict_ask_refused",
                    member=asker,
                    id=item_id,
                    field="human_input",
                    round=round_,
                    reason=f"{item_id} is settled as {item.disposition}: ask over no item what the closure left open, {hint}",
                )
                item_id = None
            question, updated = self._re_or_raise(asker, item_id=item_id, entry=entry, round_=round_)
            if updated:
                self.emit("question_updated", id=question.id, asker=asker, round=round_)
            if item_id:
                # only a needs_human stance holds the item
                escalation = self.docket.escalations.get((item_id, asker))
                if escalation is not None and escalation.state == STANDING:
                    escalation.question_id = question.id
            if entry.get("blocking") and ask_to_stop(self.docket, question, asker):
                self.emit("question_stop_requested", id=question.id, seat=asker, holders=list(question.blocked_by), round=round_)
            self._recheck_class(question, round_)

    def _re_or_raise(self, asker: str, *, item_id: str | None, entry: dict, round_: int):
        fields = {
            "text": entry["question"],
            "context": entry.get("context", ""),
            "options": entry.get("options"),
        }
        owned = self._owned_open_question(item_id, asker)
        if owned is not None:
            return owned, refresh_question(owned, asker=asker, item_id=item_id, round_=round_, **fields)
        return raise_question(self.docket, asker=asker, item_id=item_id, round_=round_, **fields)

    def _owned_open_question(self, item_id: str | None, asker: str):
        if not item_id:
            return None
        escalation = self.docket.escalations.get((item_id, asker))
        if escalation is None or escalation.state != STANDING or not escalation.question_id:
            return None
        question = self.docket.questions.get(escalation.question_id)
        if question is None or question.state != ASKED or asker not in question.askers:
            return None
        return question

    def _stance(self, *, item_id: str, agent: str, stance: str, note: str = "", evidence: str = "", round_: int) -> None:
        for event, fields in record_stance(
            self.docket, item_id=item_id, agent=agent, stance=stance, note=note, evidence=evidence, round_=round_
        ):
            self.emit(event, **fields)
        for question in self.docket.questions_for_item(item_id):
            self._recheck_class(question, round_)

    def _recheck_class(self, question, round_: int) -> None:
        now = effective_class(self.docket, question)
        before = self._class_of.get(question.id)
        self._class_of[question.id] = now
        if before and before != now:
            self.emit("question_effective_class", id=question.id, prior=before, effective=now, round=round_)

    async def _gap_ladder(self, round_: int, rejected: list[str]) -> None:
        """Ask each seat for its missing items until its cause's budget runs out, then record the rest as declined."""
        pending: dict[str, tuple[list[str], str]] = {}
        for agent in self.docket.roster:
            missing = self._still_missing(agent)
            if missing:
                cause = gap_rules.MECHANICAL if agent in rejected or _partial(self.docket, agent, round_) else gap_rules.DELIBERATE
                pending[agent] = (missing, cause)
        for _ in range(max(gap_rules.CEILING.values())):
            if not pending:
                return
            batch, plan = [], {}
            for agent, (missing, cause) in pending.items():
                groups = gap_rules.ladder_plan(missing=missing, cause=cause, asks_used=self.asks_used.get(agent, 0))
                if not groups:
                    continue  # out of budget: declined with the rest below
                chunk = groups[0]
                plan[agent] = chunk
                batch.append(
                    (
                        agent,
                        self.brief.gap(
                            chunk, deliberate=cause == gap_rules.DELIBERATE, reason="the round just closed and these are still unanswered"
                        ),
                    )
                )
            if not batch:
                break
            # a seat restarted since the round ask gets the round prompt, not the gap fragment: it has no session
            context = {agent: self._round_prompt[agent] for agent in plan if agent in self._round_prompt}
            results = await self.port.ask_seats(batch, round_=round_, phase="gap", context=context)
            for agent in plan:
                cause = pending[agent][1]
                result = results.get(agent) or RawAsk(failure="no answer")
                if result.failure:
                    raise Abort(result.failure, member=agent, round_=round_)
                self.asks_used[agent] = self.asks_used.get(agent, 0) + 1
                landed = self._apply_gap(agent, plan[agent], result, round_)
                still = self._still_missing(agent)
                if not still:
                    del pending[agent]
                else:
                    # a landed or unparsed answer is the seat still trying: keep its cause
                    pending[agent] = (still, cause if landed or result.rejected else gap_rules.DELIBERATE)
        for agent, (missing, _cause) in pending.items():
            self._decline(agent, missing, round_)

    def _still_missing(self, agent: str) -> list[str]:
        """What counts as missing: no stance on a shown item, and in plan mode no backing."""
        missing = [
            item_id
            for item_id in gap_rules.missing_items(self.docket, agent, self.shown.get(agent, []))
            if item_id in self.docket.items  # the chair's merge may have deleted one this round
        ]
        if gap_rules.missing_backing(self.docket, agent):
            missing.append("backing")
        return missing

    def _apply_gap(self, agent: str, chunk: list[str], result: RawAsk, round_: int) -> int:
        """Record the gap answer's contents; return how much applied."""
        if result.rejected:
            return 0
        data = parse_verdict(
            result.text or "",
            mode=self.docket.mode,
            me=agent,
            known_items=set(self.docket.items) | set(self.docket.item_aliases),
        ).data
        asked_items = [c for c in chunk if c != "backing"]
        landed = 0
        for position in data.get("positions") or []:
            item_id = self.docket.resolve_item(position["item"])
            if item_id not in asked_items:
                continue
            self._stance(
                item_id=item_id,
                agent=agent,
                stance=position["stance"],
                note=position.get("note", ""),
                evidence=position.get("evidence", ""),
                round_=round_,
            )
            landed += 1
            # A gap answer may withdraw a sign-off, never re-grant it.
            if self.docket.signoffs.get(agent) == round_ and item_id in self.shown.get(agent, []):
                del self.docket.signoffs[agent]
                self.emit("signoff_revoked", member=agent, round=round_, item=item_id)
        if "backing" in chunk:
            token = data.get("backing")
            if token:
                self.docket.backing[agent] = token
                landed += 1
        self._apply_asks(agent, data, round_)
        return landed

    def _decline(self, agent: str, missing: list[str], round_: int) -> None:
        items = [entry for entry in missing if entry != "backing"]
        for item_id in items:
            self.docket.stances.setdefault(item_id, {})[agent] = Stance(stance=ABSTAIN, round=round_, declined=True)
        if "backing" in missing:
            self.docket.backing[agent] = DECLINED
        self.emit("gap_declined", member=agent, round=round_, items=missing)

    async def _challenge_pass(self, round_: int) -> None:
        for (item_id, asker), escalation in list(self.docket.escalations.items()):
            if escalation.state != STANDING:
                continue
            fresh = [c for c in challenges(self.docket, item_id, round_, asker) if c["round"] == round_]
            if not fresh:
                continue
            escalation.challenges.extend(fresh)
            self.emit("escalation_challenged", item=item_id, asker=asker, by=[c["by"] for c in fresh], round=round_)
            question = self.docket.questions.get(escalation.question_id)
            text = question.text if question else ""
            challenge = self.brief.defense(item_id, fresh, text)
            round_prompt = self._round_prompt.get(asker)
            # a restarted seat has no session: its re-ask is the round with the challenge, not the fragment alone
            context = f"{round_prompt}\n\n{challenge}" if round_prompt is not None else None
            result = await self.port.ask_seat(asker, challenge, round_=round_, phase="defense", context=context)
            if result.failure:
                raise Abort(result.failure, member=asker, round_=round_)
            defended = self._apply_defense(item_id, asker, result, round_)
            if escalation.state != STANDING:
                # the defense restanced the item: the escalation is withdrawn, not demoted
                continue
            escalation.defense, escalation.defended_round = defended, round_
            question = self.docket.questions.get(escalation.question_id)
            if _answers_challenge(defended, question.text if question else ""):
                self.emit("escalation_defended", item=item_id, asker=asker, round=round_)
                continue
            demote(escalation, round_)
            release_stops(self.docket, item_id=item_id, agent=asker)
            self.emit("escalation_demoted", item=item_id, asker=asker, round=round_)
            for event, fields in drop_ask(self.docket, escalation, asker, round_):
                self.emit(event, **fields)

    def _apply_defense(self, item_id: str, asker: str, result: RawAsk, round_: int) -> str:
        if result.rejected:
            return ""
        data = parse_verdict(
            result.text or "",
            mode=self.docket.mode,
            me=asker,
            known_items=set(self.docket.items) | set(self.docket.item_aliases),
        ).data
        note, evidence, restated = "", "", False
        for position in data.get("positions") or []:
            if self.docket.resolve_item(position["item"]) != item_id:
                continue
            restated = position["stance"] == NEEDS_HUMAN
            note, evidence = position.get("note", ""), position.get("evidence", "")
            self._stance(
                item_id=item_id,
                agent=asker,
                stance=position["stance"],
                note=note,
                evidence=evidence,
                round_=round_,
            )
        for entry in data.get("human_input") or []:
            named = entry.get("item")
            if named and self.docket.resolve_item(named) == item_id and entry.get("question"):
                question, updated = self._re_or_raise(asker, item_id=item_id, entry=entry, round_=round_)
                escalation = self.docket.escalations.get((item_id, asker))
                # only a standing hold owns an ask; a defense that released the item does not adopt its ask
                if escalation is not None and escalation.state == STANDING:
                    escalation.question_id = question.id
                if updated:
                    self.emit("question_updated", id=question.id, asker=asker, round=round_)
        self._apply_asks(asker, data, round_)
        if not restated:
            return ""
        return (note + (" | " + evidence if evidence else "")).strip()

    async def _merge_new_items(self, round_: int) -> None:
        open_ids = [i for i in self.docket.order if not self.docket.items[i].closed]
        fresh = [i for i in open_ids if self.docket.items[i].opened_round == round_]
        carried = [i for i in self.pending_folds if i in set(open_ids) and not self._answered(i)]
        new = [i for i in open_ids if i in set(fresh) | set(carried)]
        if not new:
            self.pending_folds = []  # the survivors are closed or answered, and neither is ever offered
            return
        self.phase("the chair's merge of what the round raised" if fresh else "the chair's merge of what earlier rounds left un-folded")
        # the other open entries are listed too, so a duplicate of one folds into it
        await self._merge_pass(round_=round_, ids=open_ids, new=new)

    def _answered(self, item_id: str) -> bool:
        """A seat actually stanced on the entry; a declined record is a non-answer."""
        return any(not record.declined for record in self.docket.stances.get(item_id, {}).values())

    async def _merge_pass(self, round_: int, ids: list[str], *, new: list[str] | None = None) -> None:
        """`new` are the entries to group; the rest of `ids` are open entries a new one folds into. All of them are the chair's scope."""
        fresh = list(ids) if new is None else list(new)
        fresh_set = set(fresh)
        listing = _merge_listing(self.docket.items, self.adapter.detail_label, new=fresh, older=[i for i in ids if i not in fresh_set])
        merged = await self.port.chair_merge(listing, round_=round_)
        groups = merged.get("groups") or []
        applied, reason, landed = self._apply_merge(groups, shown=set(ids), round_=round_)
        self._record_pending_folds(groups, ids, landed)
        if applied is None:
            self.emit("merge_refused", round=round_, reason=reason, items=len(ids))
            return
        self.emit("chair_merge", round=round_, groups=applied)

    def _record_pending_folds(self, groups: list[dict], shown: list[str], landed: list[str]) -> None:
        """The ids the chair named in its plan and still owes a fold on: still open, not landed, and no seat has answered one."""
        named = {i for group in groups for i in (group["canonical"], *group["duplicates"])}
        still_open = [i for i in shown if i in self.docket.items and not self.docket.items[i].closed]
        self.pending_folds = [i for i in still_open if i in named and i not in landed and not self._answered(i)]

    def _apply_merge(self, groups: list[dict], *, shown: set[str], round_: int) -> tuple[int | None, str, list[str]]:
        seen: set[str] = set()
        usable = []
        raised = {i: n for n, i in enumerate(self.docket.order)}
        for group in groups:
            chair_canonical, duplicates = group["canonical"], group["duplicates"]
            if chair_canonical in seen or any(d in seen for d in duplicates):
                return None, f"{chair_canonical} is reused across groups", []
            seen.add(chair_canonical)
            seen.update(d for d in duplicates if d != chair_canonical)
            if chair_canonical not in self.docket.items:
                continue  # unknown IDs are skipped
            if self.docket.items[chair_canonical].closed:
                continue  # a merge may not widen a claim the council settled
            if chair_canonical not in shown:
                # outside the listing: it adopts nothing
                self.emit("merge_canonical_unlisted", round=round_, canonical=chair_canonical)
                continue
            named = dict.fromkeys((chair_canonical, *duplicates))  # one fold per id, whatever the chair echoed twice
            rivals = [i for i in named if i in shown and i in self.docket.items and not self.docket.items[i].closed]
            # the earliest-raised entry is the claim; it takes the chair's place when the chair named a later one
            canonical = min(rivals, key=lambda i: raised[i])
            keep = []
            for duplicate in named:
                if duplicate == canonical:
                    continue  # the group's own claim folds into nothing
                item = self.docket.items.get(duplicate)
                if item is None or item.closed:
                    continue
                if duplicate not in shown:
                    # the same for a duplicate outside the listing: it keeps its claim
                    self.emit("merge_duplicate_unlisted", round=round_, duplicate=duplicate, into=canonical)
                    continue
                if self._answered(duplicate):
                    self.emit("merge_duplicate_stanced", round=round_, duplicate=duplicate, into=canonical)
                    continue  # merging would discard verdicts
                keep.append(duplicate)
            if keep:
                if canonical != chair_canonical:
                    self.emit("merge_canonical_replaced", round=round_, chair_named=chair_canonical, canonical=canonical)
                usable.append((canonical, keep))
        for canonical, duplicates in usable:
            target = self.docket.items[canonical]
            for duplicate in duplicates:
                source = self.docket.items.pop(duplicate)
                self.docket.order.remove(duplicate)
                self.docket.item_aliases[duplicate] = canonical
                self.docket.stances.pop(duplicate, None)
                for agent in source.raised_by + source.also_reported_by:
                    if agent not in target.raised_by and agent not in target.also_reported_by:
                        target.also_reported_by.append(agent)
                for escalation_key in [k for k in self.docket.escalations if k[0] == duplicate]:
                    del self.docket.escalations[escalation_key]
                # an ask or note that names the duplicate is about the claim that survives: re-point it, so closure can moot it
                for qid in self.docket.question_order:
                    question = self.docket.questions[qid]
                    if question.item_id == duplicate:
                        question.item_id = canonical
                        self.emit("question_item_folded", id=qid, item=duplicate, into=canonical, round=round_)
                for nid in self.docket.note_order:
                    note = self.docket.human_notes[nid]
                    if note.item_id == duplicate:
                        note.item_id = canonical
                        self.emit("note_item_folded", id=nid, item=duplicate, into=canonical, round=round_)
        return len(usable), "", [canonical for canonical, _ in usable]

    def _summarize(self, round_: int) -> None:
        states = {i: derive(self.docket, i) for i in self.docket.order if not self.docket.items[i].closed}
        counts: dict[str, int] = {}
        for state in states.values():
            counts[state] = counts.get(state, 0) + 1
        signed = len(self.docket.signoffs)
        summary = f"round {round_}: {signed}/{self.docket.n} signed off"
        if counts:
            summary += " · " + ", ".join(f"{count} {state}" for state, count in sorted(counts.items()))
        record = RoundRecord(round=round_, summary=summary)
        for agent in self.docket.roster:
            stances = len(self.shown.get(agent, []))  # the items shown this round, one stance owed each
            parts = [f"{stances} stance" + ("" if stances == 1 else "s")]
            if self.docket.mode == "plan":
                token = self.docket.backing.get(agent)
                if token:
                    parts.append(f"backing {token}")
            parts.append("signed off" if self.docket.signoffs.get(agent) == round_ else "no signoff")
            record.lines.append((agent, " · ".join(parts)))
        self.docket.rounds.append(record)
        self.emit("round_summary", round=round_, signed_off=signed, states=counts)

    async def run(self) -> str:
        outcome = await self._deliberate()
        # the report's pass: close what the last passes settled, reopen nothing
        self._closure(self.docket.round, reopen=False)
        return outcome

    def _closure(self, round_: int, *, reopen: bool = True) -> None:
        """Close what the seats settled, and moot the deferred asks about the items they settled."""
        for event, fields in closure_pass(self.docket, round_, reopen=reopen):
            self.emit(event, **fields)
            if event == "item_closed" and fields["disposition"] != SPLIT:
                # a split is not an answer: the asks about it stay on the record, open and un-mooted
                for moot, detail in moot_item_asks(self.docket, item_id=fields["id"], disposition=fields["disposition"], round_=round_):
                    self.emit(moot, **detail)

    async def _deliberate(self) -> str:
        await self.phase0()
        if self.docket.mode == "plan":
            await self.publish_plan()
        else:
            await self.publish_review()
        await self._merge_asks(round_=0)
        await self._merge_notes(round_=0)
        self.docket.round = 1
        await self._checkpoint(round_=0, terminal=False)
        round_ = 1
        while round_ <= self._ceiling:
            await self.run_round(round_)
            outcome = await self._after_round(round_)
            if outcome != GO:
                return outcome
            round_ += 1
        return ROUND_LIMIT

    async def _after_round(self, round_: int) -> str:
        await self._listen(round_)
        await self._direction_ask(round_)
        provisional, _ = evaluate(self.docket)
        stale = self._stale and not self.checkpoint_moved
        terminal = provisional != GO or stale or round_ >= self._ceiling
        if terminal:
            settled = signature(self.docket)
            await self._peer_pass(round_)
            if (moved := signature(self.docket)) != settled:
                self.previous_signature = moved
                stale = False
        outcome = await self._checkpoint(round_=round_, terminal=terminal)
        if outcome is not None:
            return outcome
        if self.checkpoint_moved:
            self._ceiling = max(self._ceiling, round_ + 1)
            self.previous_signature = signature(self.docket)
            self.checkpoint_moved = False
            self.emit("round_continue", round=round_, reason="an answer buys a full round")
            return GO
        action, reason = evaluate(self.docket)
        if action != GO:
            return await self._terminate(round_, action, reason)
        parked = parked_items(self.docket)
        if stale:
            outcome, why = STALEMATE, "two consecutive rounds with no movement"
            if parked:
                outcome, why = CONVERGED_PARKED, why + park_reason(parked)
            return await self._terminate(round_, outcome, why, parked=parked)
        if round_ >= self._ceiling:
            unasked = self._mark_unasked()
            outcome, why = ROUND_LIMIT, f"round limit ({self._ceiling}) reached"
            if parked:
                outcome, why = CONVERGED_PARKED, why + park_reason(parked)
            return await self._terminate(round_, outcome, why, unasked=unasked, parked=parked)
        self.emit("round_continue", round=round_, reason=reason)
        return GO

    async def _terminate(self, round_: int, outcome: str, reason: str, *, parked: list[str] | None = None, **extra) -> str:
        """The run's end: the open asks take their ledger marks, and a park rides its items and,
        on a no-human run, the council's defaults."""
        # a terminal checkpoint that waited marks nothing itself: the run ends on its reading after it; the
        # event carries the rollup on every path, not only the one that computes it ahead
        if "unasked" not in extra:
            extra["unasked"] = self._mark_unasked()
        if outcome == CONVERGED_PARKED:
            if parked is None:
                parked = parked_items(self.docket)
            extra["parked"] = parked
            extra["defaults"] = await self._park_defaults(round_, parked)
        self.emit("termination", outcome=outcome, reason=reason, round=round_, **extra)
        return outcome

    def _open_asks(self) -> list:
        """The asks a seat raised that are still open."""
        return [q for q in self.docket.questions.values() if q.state == ASKED and not q.direction_ask and q.askers]

    async def _merge_asks(self, round_: int) -> None:
        """The chair folds the asks that want one decision; an unreadable chair reply folds nothing.
        An ask set the chair has already read is not read again.
        """
        asks = self._open_asks()
        if len(asks) < 2 or len({agent for q in asks for agent in q.askers}) < 2:
            return
        if _ask_signature(asks) == self._folded_asks:
            return
        self.phase("the chair folding the asks")
        try:
            merged = await self.port.chair_merge_questions(self._ask_listing(asks), round_=round_)
        except Abort as failure:
            self.emit("chair_ask_merge_unreadable", round=round_, reason=str(failure), asks=len(asks))
            return
        events, reason = merge_asks(self.docket, groups=merged.get("groups") or [], round_=round_)
        if reason:
            self.emit("chair_ask_merge_refused", round=round_, reason=reason, asks=len(asks))
            return
        for event, fields in events:
            self.emit(event, **fields)
        for question in asks:
            self._recheck_class(question, round_)
        self._folded_asks = _ask_signature(self._open_asks())

    async def _merge_notes(self, round_: int) -> None:
        """The chair folds the notes that say the same thing; an unreadable chair reply folds nothing.
        Round 0 only: phase 0 is independent, so the seats' own prompts cannot keep the duplicates apart.
        """
        standing = [self.docket.human_notes[nid] for nid in self.docket.note_order if self.docket.human_notes[nid].state == STANDING]
        if len(standing) < 2 or len({note.by for note in standing}) < 2:
            return
        self.phase("the chair folding the notes")
        try:
            merged = await self.port.chair_merge_notes(self._note_listing(standing), round_=round_)
        except Abort as failure:
            self.emit("chair_note_merge_unreadable", round=round_, reason=str(failure), notes=len(standing))
            return
        events, reason = merge_notes(self.docket, groups=merged.get("groups") or [], round_=round_)
        if reason:
            self.emit("chair_note_merge_refused", round=round_, reason=reason, notes=len(standing))
            return
        for event, fields in events:
            self.emit(event, **fields)

    async def _peer_pass(self, round_: int) -> None:
        """Once, before the run ends: every seat gets one last look at the asks the human will not be shown —
        answer one, back one, drop one's own, or stance away from an item a peer settled. It also lets the seat
        that raised an ask say a peer's answer was not enough, and it reads `notes` and `retract_note`.
        Nothing else in that reply is read.
        """
        from .termination import held_back_questions

        if self._peer_pass_done:
            return
        weighing = held_back_questions(self.docket)
        if not weighing:
            return
        self._peer_pass_done = True
        self.phase("the last look at the asks before you are asked")
        self.emit("peer_pass_start", round=round_, asks=[q.id for q in weighing])
        message = self.brief.peer_pass(self._ask_listing(weighing))
        results = await self.port.ask_seats([(agent, message) for agent in self.docket.roster], round_=round_, phase="seconding")
        known = set(self.docket.items) | set(self.docket.item_aliases)
        replies: dict[str, dict] = {}
        for agent in self.docket.roster:
            result = results.get(agent) or RawAsk()
            # a seat that fails this pass simply says nothing
            if result.failure or result.rejected:
                continue
            replies[agent] = parse_verdict(result.text or "", mode=self.docket.mode, me=agent, known_items=known).data
        # answers and seconds land before any insistence is read, and releases go last: a releasing stance takes
        # its own stop and ask with it
        for agent, data in replies.items():
            self._retract_notes(data.get("retract_note") or [], agent, round_)
            self._notes(data.get("notes") or [], agent, round_)
            self._apply_asks(agent, data, round_)
        self._read_insists(seen=round_)
        for agent, data in replies.items():
            self._release_holds(agent, data, round_)
        self._closure(round_, reopen=False)

    def _release_holds(self, agent: str, data: dict, round_: int) -> None:
        """On that pass only one stance is read: a seat letting go of an item it holds."""
        for position in data.get("positions") or []:
            item_id, stance = self.docket.resolve_item(position["item"]), position["stance"]
            if stance == NEEDS_HUMAN:
                reason = "opening or keeping a hold is a round's work: leave the item out of this reply"
            elif self.docket.is_standing(item_id, agent):
                self._stance(
                    item_id=item_id,
                    agent=agent,
                    stance=stance,
                    note=position.get("note", ""),
                    evidence=position.get("evidence", ""),
                    round_=round_,
                )
                self.emit("hold_released", item=item_id, seat=agent, stance=stance, round=round_)
                continue
            elif stance == DISAGREE:
                reason = "that pass releases holds and opens none: an objection belongs in a round"
            else:
                continue  # a seat that holds nothing changes nothing
            self.emit("verdict_ask_refused", member=agent, id=item_id, field="positions", round=round_, reason=reason)

    def _ask_listing(self, questions: list) -> str:
        blocks = []
        for question in questions:
            lines = [f"### {question.id}" + (f" (on {question.item_id})" if question.item_id else ""), question.text]
            if question.context:
                lines.append(f"context: {question.context}")
            lines.append(f"asked by: {', '.join(question.askers) or 'the chair'}")
            if question.raised_by and question.raised_by != question.askers:
                lines.append(f"raised by: {', '.join(question.raised_by)}")
            for seat, said in question.also_asked.items():
                lines.append(f"asked as well by {seat}: {said}")
            for seat, answer in question.peer_answers.items():
                lines.append(f"answered instead of asking: {seat}: {answer}")
            for number, option in enumerate(question.options, start=1):
                lines.append(f"{number}) {option}")
            blocks.append("\n".join(lines))
        return "\n\n".join(blocks)

    def _note_listing(self, notes: list) -> str:
        blocks = []
        for note in notes:
            kind = " [correction]" if note.kind == "correction" else ""
            lines = [f"### {note.id}{kind}" + (f" (on {note.item_id})" if note.item_id else ""), note.text, f"by: {note.by}"]
            blocks.append("\n".join(lines))
        return "\n\n".join(blocks)

    def _mark_unasked(self) -> list[str]:
        """Label the asks the run ends on, and return the ones the human was never shown."""
        from .termination import unsettled_questions

        never_asked = []
        for question in unsettled_questions(self.docket):
            # a held-back marker already says why the human never saw it; so does no-human
            if question.state != ASKED or any(marker in question.markers for marker in HELD_BACK) or NO_HUMAN in question.markers:
                continue
            # a waiting checkpoint showed it; a different marker from never asking
            marker = "unanswered" if question.id in self._asked_of_human else "unasked"
            if marker not in question.markers:
                question.markers.append(marker)
            if marker == "unasked":
                never_asked.append(question.id)
        return never_asked

    async def _park_defaults(self, round_: int, parked: list[str]) -> list[dict]:
        """A no-human run ends parked: the chair consolidates each held item's council default and the
        written-in assumption, so the report carries them. A run with a human parks on the human's own
        verdicts and takes no default, a phase docket of a build run reports no park, and an unreadable
        chair pass parks without one."""
        if not self._consolidate_park or self.docket.human != "none" or not parked:
            return []
        self.phase("the chair consolidating the council's defaults")
        try:
            data = await self.port.chair_defaults(self._park_listing(parked), round_=round_)
        except Abort as failure:
            self.emit("chair_default_unreadable", round=round_, reason=str(failure), items=len(parked))
            return []
        return self._apply_park_defaults(data.get("defaults") or [], parked, round_)

    def _park_listing(self, parked: list[str]) -> str:
        blocks = []
        for item_id in parked:
            item = self.docket.items[item_id]
            lines = [f"### {item.id} ({item.severity})", item.claim, "- stances:"]
            for agent in self.docket.roster:
                record = self.docket.stance(item_id, agent)
                if record is None:
                    continue
                line = f"  - {self.names.get(agent, agent)} ({agent}): {record.stance}"
                if record.declined:
                    line += " (declined)"
                if record.note:
                    line += f" — {record.note}"
                if record.evidence:
                    line += f" | evidence: {record.evidence}"
                lines.append(line)
            for escalation in self.docket.standing_escalations(item_id):
                question = self.docket.questions.get(escalation.question_id)
                if question is None:
                    continue
                asker = self.names.get(escalation.asker, escalation.asker)
                lines.append(f"- standing question {question.id} (from {asker}): {question.text}")
                if question.context:
                    lines.append(f"  - context: {question.context}")
                for seat, answer in question.peer_answers.items():
                    lines.append(f"  - answered instead of asking, {self.names.get(seat, seat)}: {answer}")
                for number, option in enumerate(question.options, start=1):
                    lines.append(f"  - {number}) {option}")
            for note in item_notes(self.docket, item_id):
                lines.append(f"- note {note.id} ({self.names.get(note.by, note.by)}): {note.text}")
            blocks.append("\n".join(lines))
        return "\n\n".join(blocks)

    def _apply_park_defaults(self, rows: list[dict], parked: list[str], round_: int) -> list[dict]:
        out: list[dict] = []
        seen: set[str] = set()
        for row in rows:
            item_id = self.docket.resolve_item(str(row.get("item") or ""))
            default = str(row.get("default") or "")
            # the parser already drops a line without a default; the docket is the backstop for an id the
            # park does not name, and an item named twice records once
            if item_id not in parked or item_id in seen or not default:
                continue
            item = self.docket.items[item_id]
            item.parked_default = default
            item.parked_assumption = str(row.get("assumption") or "")
            seen.add(item_id)
            self.emit("item_parked_default", id=item_id, default=item.parked_default, assumption=item.parked_assumption, round=round_)
            out.append({"id": item_id, "default": item.parked_default, "assumption": item.parked_assumption})
        return out

    async def _checkpoint(self, round_: int, *, terminal: bool):
        from .escalations import effective_class
        from .termination import unsettled_questions

        open_asks = unsettled_questions(self.docket)
        asked = [q for q in open_asks if showable(self.docket, q)]
        if terminal:
            self._mark_held_back([q for q in open_asks if q not in asked], round_)
        if self.docket.human == "none":
            # no human is on this run: the asks are the report's, not a checkpoint's
            for question in asked:
                if NO_HUMAN not in question.markers:
                    question.markers.append(NO_HUMAN)
            asked = []
        ask = asked
        listing = ask
        pending_notes = unshown(self.docket)
        if not listing:
            if pending_notes:
                # no asks to show; the notes are the reason for the checkpoint
                self.phase("the notes for you")
                await self.port.checkpoint([], round_=round_, terminal=terminal, listing=[], waiting=False, notes=pending_notes)
                mark_shown(pending_notes, round_)
            self.emit(
                "human_checkpoint",
                round=round_,
                ask_set=[],
                waited=False,
                answered=0,
                skipped=0,
                terminal=terminal,
                notes=[n.id for n, _kind in pending_notes],
            )
            return None
        at_ceiling = round_ >= self._ceiling
        blocking = any(effective_class(self.docket, q) == "blocking" for q in ask)
        # the ceiling asks too, on the grace budget — or once an off-cycle answer has bought a round
        waiting = (
            self.docket.human == "blocking" and (terminal or blocking) and (not at_ceiling or self._grace_left > 0 or self.checkpoint_moved)
        )
        if self.docket.human == "non_blocking":
            # shown is asked: the checkpoint puts the asks in front of the human without holding the run
            self._asked_of_human.update(q.id for q in ask)
        if terminal and not waiting:
            self._mark_unasked()
        self.phase(WAITING if waiting else "showing you the asks")
        self.docket.parked_on = [q.id for q in ask] if waiting else []
        try:
            outcome = await self.port.checkpoint(
                ask, round_=round_, terminal=terminal, listing=listing, waiting=waiting, notes=pending_notes
            )
        finally:
            self.docket.parked_on = []
            self.phase("applying what you said")
        # the block reached the console whether or not the run waited
        mark_shown(pending_notes, round_)
        if outcome.waited:
            self._asked_of_human.update(q.id for q in ask)
        self.emit(
            "human_checkpoint",
            round=round_,
            ask_set=[q.id for q in listing],
            waited=outcome.waited,
            answered=len(outcome.answers),
            skipped=len(outcome.skipped),
            terminal=terminal,
            notes=[n.id for n, _kind in pending_notes],
        )
        self._apply_human(outcome, round_, at_ceiling=at_ceiling)
        # close what the disposition settled: the reading below would call a settled item work
        if outcome.answers or outcome.skipped:
            self._closure(round_, reopen=False)
        # an answer from the human beats a terminal reading of the docket
        if terminal and not outcome.any_answer:
            action, reason = evaluate(self.docket)
            if action != GO:
                return await self._terminate(round_, action, reason)
        return None

    async def _listen(self, round_: int) -> None:
        """Answers the human gave while the run was working, applied at a boundary with no ask in flight."""
        self.phase("reading what you typed")
        outcome = await self.port.drain_human()
        if not (outcome.answers or outcome.skipped or outcome.recommendations):
            return
        self.emit(
            "human_answer_off_cycle",
            round=round_,
            answered=sorted(outcome.answers),
            declined=list(outcome.skipped),
            explained=sorted(outcome.recommendations),
        )
        self._apply_human(outcome, round_, at_ceiling=round_ >= self._ceiling)

    def _apply_human(self, outcome: CheckpointOutcome, round_: int, *, at_ceiling: bool) -> None:
        """What the human's dispositions do to the docket: the checkpoint and the off-cycle drain apply them alike."""
        selections: dict[str, int] = {}
        for qid, number in outcome.answer_options.items():
            question = self.docket.questions.get(qid)
            if question is None:
                self.emit(
                    "answer_option_rejected",
                    id=qid,
                    option=number,
                    menu=0,
                    reason="no such question is on the docket, so its option and its answer are both dropped",
                )
                continue
            if not 1 <= number <= len(question.options):
                self.emit(
                    "answer_option_rejected",
                    id=qid,
                    option=number,
                    menu=len(question.options),
                    reason=f"its menu holds {len(question.options)} option(s), so that number was never shown — the answer stands in "
                    "the human's own words and records no menu line",
                )
                continue
            if outcome.answers.get(qid) != question.options[number - 1]:
                self.emit(
                    "answer_option_rejected",
                    id=qid,
                    option=number,
                    menu=len(question.options),
                    reason=f"option {number} is {question.options[number - 1]!r} and the answer is not those words — the answer "
                    "stands in the human's own words and records no menu line",
                )
                continue
            selections[qid] = number
        for qid, answer in outcome.answers.items():
            question = self.docket.questions.get(qid)
            if question is None:
                continue
            question.state = ANSWERED
            question.answer, question.answer_round = answer, round_
            number = selections.get(qid) or 0
            if number:
                question.answer_option = number
                question.answer_option_text = question.options[number - 1]
            self._retire_covered(question, round_, answered=True)
        for qid in outcome.skipped:
            question = self.docket.questions.get(qid)
            if question is None:
                continue
            question.state = SKIPPED
            self._retire_covered(question, round_, answered=False)
        for qid, text in outcome.recommendations.items():
            question = self.docket.questions.get(qid)
            if question is not None:
                question.recommendation, question.recommendation_round = one_line(text), round_
        if not outcome.any_answer:
            return
        if at_ceiling and not self.checkpoint_moved:
            if self._grace_left <= 0:
                self.emit("answer_buys_no_round", round=round_, answered=len(outcome.answers))
                return
            self._grace_left -= 1
            self.emit(
                "grace_round_bought",
                round=round_ + 1,
                answered=len(outcome.answers),
                grace_left=self._grace_left,
                round_limit=self._ceiling,
            )
        self.checkpoint_moved = True
        self.emit("answer_buys_a_round", round=round_ + 1, answered=len(outcome.answers))

    def _mark_held_back(self, held_asks: list, round_: int) -> None:
        """Mark the asks the human will not be shown; one a seat backs later loses the mark."""
        for question in held_asks:
            marker = held_back(self.docket, question)
            if not marker or marker in question.markers:
                continue
            question.markers.append(marker)
            if marker == UNBACKED:
                self.emit("question_unseconded", id=question.id, askers=list(question.askers), round=round_)
        for question in self.docket.questions.values():
            if showable(self.docket, question):
                question.markers = [m for m in question.markers if m not in HELD_BACK]

    def _retire_covered(self, question, round_: int, *, answered: bool) -> None:
        for (item_id, asker), escalation in list(self.docket.escalations.items()):
            if escalation.question_id != question.id and (item_id != question.item_id or asker not in question.askers):
                continue
            if escalation.state != STANDING:
                continue
            retire(escalation, round_)
            self.emit("escalation_retired", item=item_id, asker=asker, question=question.id, round=round_, answered=answered)


#: rounds the same camps may stand before the split goes to the human
_SPLIT_ROUNDS = 3

#: of a plan's stages, how many reach the human's menu
_MENU_STAGES = 3


def _menu_line(text: str, width: int = 90) -> str:
    """The first line of a plan, clipped for the human's menu: unlike one_line it drops the rest."""
    line = next((line.strip() for line in (text or "").splitlines() if line.strip()), "")
    return line if len(line) <= width else line[: width - 1] + "…"


def _ask_signature(questions: list) -> tuple:
    """What the chair reads about the asks; an unchanged signature folds nothing."""
    return tuple((q.id, q.text, q.item_id, tuple(q.askers), tuple(sorted(q.peer_answers))) for q in questions)


def _plan_text(artifact: dict) -> str:
    text = (artifact.get("text") or "").strip()
    stages = [f"- stage: {state}" for state in _stage_states(artifact)]
    return "\n".join(([text] if text else []) + stages)


def _stage_states(artifact: dict) -> list[str]:
    return [str(stage.get("state") or "").strip() for stage in artifact.get("stages") or [] if str(stage.get("state") or "").strip()]


def _partial(docket: Docket, agent: str, round_: int) -> bool:
    open_ids = [i for i in docket.order if not docket.items[i].closed]
    answered = sum(1 for i in open_ids if (r := docket.stance(i, agent)) and r.round == round_)
    return 0 < answered < len(open_ids)


def _answers_challenge(defense: str, question: str) -> bool:
    said = _tokens(defense)
    return bool(said - _tokens(question))


def _tokens(text: str) -> set[str]:
    return {word for word in "".join(c if c.isalnum() else " " for c in (text or "").casefold()).split() if len(word) > 3}


#: the two headings of the merge listing, as the mode briefings name them
MERGE_NEW_HEADING = "## Entries to group"
MERGE_OLDER_HEADING = "## Already on the docket: fold one of the grouped entries into one of these, never these into each other"


def _merge_listing(items, detail_label: str, *, new: list[str], older: list[str]) -> str:
    """The chair's whole scope: what to group, then the open entries a new one folds into."""
    out = [MERGE_NEW_HEADING, "", "\n".join(_merge_entry(items[i], detail_label) for i in new)]
    if older:
        out += ["", MERGE_OLDER_HEADING, "", "\n".join(_merge_entry(items[i], detail_label) for i in older)]
    return "\n".join(out)


def _merge_entry(item, detail_label: str) -> str:
    lines = [f"- {item.id}: {item.claim}"]
    if item.detail:
        lines.append(f"    {detail_label}: {item.detail}")
    if item.evidence:
        lines.append(f"    evidence: {item.evidence}")
    return "\n".join(lines)


def _stage_name(stage) -> str:
    if isinstance(stage, dict):
        return str(stage.get("name") or stage.get("title") or "")
    return str(stage)
