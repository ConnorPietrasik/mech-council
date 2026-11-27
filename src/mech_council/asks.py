from __future__ import annotations

import asyncio
import contextlib
import math
import os
import time
from dataclasses import dataclass, field

from .config import Council, MemberSpec, provider_seat_pool
from .console import Console
from .extraction import extract
from .members import Members
from .pi_rpc import Answer, ChildGone, ProtocolError
from .process import spawn
from .prompts import common

REPAIR_ASKS = 2
#: The provider-error ladder's waits, in seconds, before each "continue" prompt.
#: `COUNCIL_CONTINUE_WAITS_S` (comma-separated seconds) overrides them for a run.
CONTINUE_WAITS_S = (10.0, 30.0)
#: All members drop their queues at once, under one budget.
ABORT_ALL_BUDGET_S = 10.0
#: How long an aborted ask waits for the watchdog's restart to land before restarting the seat itself.
REPLACEMENT_WAIT_S = 120.0


def round_note(round_: int | None) -> str:
    return "" if round_ is None else f" (round {round_})"


def round_field(round_: int | None) -> dict[str, int]:
    return {} if round_ is None else {"round": round_}


def _continue_waits(raw: str | None) -> tuple[float, ...] | None:
    """The `COUNCIL_CONTINUE_WAITS_S` override: comma-separated non-negative seconds, one per continue rung.
    None where the value is absent, empty or unparseable, so the defaults hold."""
    if raw is None or not raw.strip():
        return None
    waits: list[float] = []
    for part in raw.split(","):
        part = part.strip()
        if not part:
            continue
        try:
            wait = float(part)
        except ValueError:
            return None
        if not math.isfinite(wait) or wait < 0:
            return None
        waits.append(wait)
    return tuple(waits) or None


def _continues_word(n: int) -> str:
    return "a continue" if n == 1 else f"{n} continues"


def _ladder_note(continues_spent: int, nudges_spent: int, restarted: bool) -> str:
    """What the ask's continue-nudge-restart ladder spent before failing, for the AskLost message."""
    spent = []
    if continues_spent:
        spent.append(_continues_word(continues_spent))
    if nudges_spent:
        spent.append("a nudge" if nudges_spent == 1 else f"{nudges_spent} nudges")
    if restarted:
        spent.append("a restart")
    return " and ".join(spent)


class AskUnusable(Exception):
    def __init__(self, label: str, provider: str | None, model: str | None, detail: str, prompts: int) -> None:
        super().__init__(
            f"{label} is unusable ({provider or 'default provider'}/{model or 'pi default'}): {detail} after {prompts} prompt(s)"
        )
        self.label, self.provider, self.model = label, provider, model
        self.detail, self.prompts = detail, prompts


class AskLost(Exception):
    def __init__(self, label: str, provider: str | None, model: str | None, round_: int | None, detail: str) -> None:
        super().__init__(f"{label} failed{round_note(round_)} ({provider or 'default provider'}/{model or 'pi default'}): {detail}")
        self.label, self.provider, self.model = label, provider, model
        self.round, self.detail = round_, detail


@dataclass
class Outcome:
    text: str = ""
    failure: str | None = None  # a batch sets it; a single ask raises instead
    data: object = None
    errors: list[str] = field(default_factory=list)
    rejected: bool = False  # extraction refused the message
    repairs: int = 0
    prompts: int = 0


def needs_repair(parsed: object) -> bool:
    """An unreadable reply, or a field the extraction would rather not guess."""
    return _unreadable(parsed) or bool(getattr(parsed, "refused", None))


def _unreadable(parsed: object) -> bool:
    """The whole reply's shape is wrong: the only case that forfeits the message."""
    return bool(getattr(parsed, "invalid", False) or getattr(parsed, "errors", None))


def _problems(parsed: object) -> list[str]:
    """What the message got wrong, as sentences for the seat."""
    return list(getattr(parsed, "problems", None) or getattr(parsed, "errors", None) or [])


class Lanes:
    def __init__(self, council: Council, members: Members, console: Console) -> None:
        self.council = council
        self.members = members
        self.console = console
        self.pools: dict[str | None, asyncio.Semaphore] = {}
        for agent in council.agents:
            if agent.provider not in self.pools:
                self.pools[agent.provider] = asyncio.Semaphore(max(1, provider_seat_pool(council, agent.provider)))
        raw_waits = os.environ.get("COUNCIL_CONTINUE_WAITS_S")
        waits = _continue_waits(raw_waits)
        if raw_waits is not None and raw_waits.strip() and waits is None:
            self.console.event("continue_waits_ignored", value=raw_waits)
            self.console.say(f"COUNCIL_CONTINUE_WAITS_S {raw_waits!r} is unparseable — the default waits hold")
        self.continue_waits_s = waits or CONTINUE_WAITS_S
        self.chair_slot = asyncio.Semaphore(1)
        #: label → file_base while an ask is in flight
        self.in_flight: dict[str, str] = {}
        self.chair_busy = False
        self.prompts: dict[str, int] = {}  # prompts spent per member
        self.nudges: dict[str, int] = {}  # watchdog nudges spent by the seat's current session, so the chair can see them
        self._nudge_why: dict[str, str] = {}  # file_base → the chair's reason, read by the seat's in-flight ask
        self.closing = False  # set by `abort_all`: no replacement is coming after these aborts
        self._restart_failed: set[str] = set()  # seats whose last restart here failed: an aborted ask bails on one, not at the deadline

    async def ask_agent(
        self,
        agent_id: str,
        message: str,
        *,
        round_: int,
        kind: str,
        parse_kw: dict,
        phase: str = "round",
        classify_unusable: bool = False,
        context: str | None = None,
    ) -> Outcome:
        """`context` is the self-contained prompt this ask continues: a restarted seat is re-asked it instead of a fragment.
        It defaults to the message itself — every pass is self-contained unless it says otherwise."""
        spec = self.members.spec_for(self.members.file_base_for(agent_id))
        async with self.pools[spec.provider]:
            return await self._mediated(
                agent_id,
                message,
                round_=round_,
                kind=kind,
                parse_kw=parse_kw,
                phase=phase,
                timeout=None,
                classify_unusable=classify_unusable,
                context=context,
            )

    async def ask_seats(
        self,
        batch,
        *,
        round_: int,
        kind: str,
        phase: str,
        parse_for,
        classify_unusable: bool = False,
        context: dict[str, str] | None = None,
    ) -> dict[str, Outcome]:

        async def guarded(agent, message):
            try:
                return await self.ask_agent(
                    agent,
                    message,
                    round_=round_,
                    kind=kind,
                    parse_kw=parse_for(agent),
                    phase=phase,
                    classify_unusable=classify_unusable,
                    context=(context or {}).get(agent),
                )
            except (AskUnusable, AskLost) as failure:
                return Outcome(text=str(failure), failure=str(failure))

        tasks = [asyncio.create_task(guarded(agent, message)) for agent, message in batch]
        done = await asyncio.gather(*tasks)
        return {b[0]: outcome for b, outcome in zip(batch, done)}

    async def ask_chair(
        self,
        message: str,
        *,
        round_: int | None,
        phase: str,
        kind: str,
        timeout: float,
        parse_kw: dict | None = None,
        classify_unusable: bool = False,
    ) -> Outcome:
        async with self.chair_slot:
            self.chair_busy = True
            try:
                return await self._mediated(
                    self.council.chair.file_base,
                    message,
                    round_=round_,
                    kind=kind,
                    parse_kw=parse_kw or {},
                    phase=phase,
                    timeout=timeout,
                    classify_unusable=classify_unusable,
                )
            finally:
                self.chair_busy = False

    async def restart_member(self, file_base: str, *, why: str) -> None:
        self._restart_failed.discard(file_base)  # a new attempt supersedes an old failure
        try:
            await self.members.restart(file_base, why=why)
        except Exception:
            self._restart_failed.add(file_base)
            raise
        # a fresh session starts un-interrupted: the old count would mislead the chair
        self.nudges.pop(file_base, None)

    async def nudge_member(self, file_base: str, *, why: str) -> None:
        """Interrupt the seat's turn and leave the chair's reason for its in-flight ask,
        which re-prompts the same session with it: the context survives the nudge."""
        member = self.members.members.get(file_base)
        if member is None or file_base not in self.in_flight.values():
            return
        self._nudge_why[file_base] = why
        # an abort that settles no ask leaves no answer to carry the reason: a stale one would be read by the seat's next interrupted ask
        if not await member.rpc.abort() or file_base not in self.in_flight.values():
            self._nudge_why.pop(file_base, None)

    async def abort_member(self, file_base: str) -> None:
        member = self.members.members.get(file_base)
        if member is not None:
            with contextlib.suppress(Exception):
                await member.rpc.abort()

    async def message(self, key: str, message: str, *, round_: int, phase: str) -> Outcome:
        """A direct message, prose in prose out: the chair its own slot, a seat the pool."""
        try:
            if key == self.council.chair.file_base:
                return await self.ask_chair(message, round_=round_, phase=phase, kind="prose", timeout=self.council.chair_timeout_sec)
            file_base = self.members.file_base_for(key)
            if file_base in self.in_flight.values():
                # a seat mid-ask cannot take a second prompt: refusing is the cheap path, restarting it is not
                return Outcome(text="", failure=f"{self.display_for(file_base)} is mid-ask; try again at the next checkpoint")
            return await self.ask_agent(key, message, round_=round_, phase=phase, kind="prose", parse_kw={})
        except (AskUnusable, AskLost) as failure:
            return Outcome(text="", failure=str(failure))

    def resolve(self, label: str) -> str | None:
        """The file_base behind a digest label: a seat's id, file_base or name."""
        for spec in self.council.agents:
            if label in (spec.id, spec.file_base, spec.name):
                return spec.file_base
        return None

    def label_for(self, file_base: str) -> str:
        """The digest label behind a file_base: a seat's global id, `chair` for the chair."""
        return self.members.label_for(file_base)

    def display_for(self, file_base: str) -> str:
        return self.members.display_for(file_base)

    def digest(self) -> list[dict]:
        from .render import preview

        rows = []
        for label, file_base in sorted(self.in_flight.items()):
            member = self.members.members.get(file_base)
            activity = getattr(getattr(member, "rpc", None), "activity", None)
            if activity is None:
                continue
            age = activity.age()
            # the chair has had a pass with the preview already: a seat still silent a whole pass later gets the whole call
            stuck = self.council.watchdog_sec > 0 and not activity.compacting and age >= 2 * self.council.watchdog_sec
            args = dict(project=self.council.project, tool_name=activity.last_tool)
            rows.append(
                {
                    "agent": label,
                    "file_base": file_base,
                    "elapsed": round(time.monotonic() - activity.started, 1),
                    "idle": round(age, 1),
                    "events": activity.events,
                    "tool_name": activity.last_tool,
                    "last_event": activity.last_event_name,
                    "compacting": activity.compacting,
                    "last_tool": preview.preview(activity.last_tool_args, **args),
                    "last_tool_full": preview.preview(activity.last_tool_args, limit=None, **args) if stuck else None,
                    "nudges": self.nudges.get(file_base, 0),
                }
            )
        return rows

    async def _mediated(
        self,
        agent_id: str,
        message: str,
        *,
        round_: int | None,
        kind: str,
        parse_kw: dict,
        phase: str,
        timeout: float | None,
        classify_unusable: bool,
        context: str | None = None,
    ) -> Outcome:
        file_base = self.members.file_base_for(agent_id)
        label = self.members.label_for(file_base)
        who = self.members.display_for(file_base)
        outcome = Outcome()
        started = time.monotonic()
        # the prompt a fresh process must be given, whatever this pass is asking: the pass's own, or its continuation's
        full = context if context is not None else message
        text = await self._prompt_with_restart(
            file_base,
            message,
            label=label,
            round_=round_,
            timeout=timeout,
            outcome=outcome,
            classify_unusable=classify_unusable,
            context=full,
        )
        self.console.say(f"{who}: {kind} answered in {time.monotonic() - started:.1f}s{round_note(round_)}")
        parsed = extract(kind, text, **parse_kw)
        while needs_repair(parsed) and outcome.repairs < REPAIR_ASKS:
            outcome.repairs += 1
            hint = "; ".join(_problems(parsed)) or "the answer did not match the schema"
            outcome.errors = _problems(parsed)
            self.console.event("verdict_rejected", member=label, **round_field(round_), reason=hint, repair=outcome.repairs, phase=phase)
            self.console.say(f"{who}: answer refused ({hint}) — repair {outcome.repairs}/{REPAIR_ASKS}")
            text = await self._prompt_with_restart(
                file_base,
                common.repair_ask(self.council.mode, phase, hint, text, self.council.human),
                label=label,
                round_=round_,
                timeout=timeout,
                outcome=outcome,
                classify_unusable=False,
                context=full,
            )
            parsed = extract(kind, text, **parse_kw)
        outcome.text = text
        if needs_repair(parsed):
            outcome.errors = _problems(parsed) or ["no JSON object in the answer"]
            if _unreadable(parsed):
                outcome.rejected = True
                self.console.event(
                    "verdict_rejected",
                    member=label,
                    **round_field(round_),
                    reason=outcome.errors[0],
                    repair=outcome.repairs,
                    final=True,
                    phase=phase,
                )
                self.console.say(f"{who}: message rejected after {outcome.repairs} repair re-ask(s)")
                return outcome
            for entry in getattr(parsed, "refused", []):
                self.console.event("verdict_field_refused", member=label, **round_field(round_), phase=phase, **entry)
            self.console.say(f"{who}: kept the answer, refused: {'; '.join(_problems(parsed))}{round_note(round_)}")
        outcome.data = parsed
        return outcome

    def _give_up(
        self, who: str, spec: MemberSpec, round_: int | None, detail: str, spent: str, unusable: bool, prompts: int
    ) -> AskUnusable | AskLost:
        """The ladder's exit: the provider refusing the seat's first ask makes the seat unusable;
        every other spent ladder is a lost ask. `spent` is the rungs the ladder spent, "" where none were."""
        if unusable:
            text = f"{detail} (the ladder spent {spent})" if spent else detail
            return AskUnusable(who, spec.provider, spec.model, text, prompts)
        text = f"{detail} (after {spent})" if spent else detail
        return AskLost(who, spec.provider, spec.model, round_, text)

    async def _continue_ladder(
        self,
        file_base: str,
        detail: str,
        *,
        member: spawn.Member,
        who: str,
        label: str,
        round_: int | None,
        timeout: float | None,
        outcome: Outcome,
    ) -> tuple[Answer | None, int, str]:
        """The provider-error rungs before the recreate: wait the blip out, then ask the same session to
        continue — the context survives it. A replaced session never gets a continue: it has no ask to
        continue from; an aborted one is returned to be settled as an abort. Returns (answer, continues
        spent, detail); answer is None when the rungs are spent or the seat was replaced mid-ladder."""
        spent = 0
        for wait in self.continue_waits_s:
            self.console.say(f"{who}: provider error ({detail}) — waiting {wait:g}s, then asking it to continue")
            await asyncio.sleep(wait)
            if self.members.members.get(file_base) is not member:
                # the replacement landed while the ladder waited: its continue would go to a session that never had the ask
                return None, spent, f"{detail}; the seat was replaced while the ladder waited"
            try:
                _rung, answer = await self._prompt(file_base, common.continue_ask(detail), timeout=timeout, label=label)
            except (ChildGone, ProtocolError, TimeoutError, OSError) as error:
                self._nudge_why.pop(file_base, None)
                # the provider error is the root; the death is what ended the rung, not what replaced the story
                return None, spent, f"{detail}; the continue died: {str(error) or type(error).__name__}"
            outcome.prompts += 1
            spent += 1
            # an aborted continue settles as the interrupt, outside, where the reason is read: its error, if any, spends no rung
            if not answer.errored or answer.aborted:
                return answer, spent, detail
            detail = answer.error_message or f"stopReason: {answer.stop_reason or 'error'}"
            self.console.event("provider_error", member=label, **round_field(round_), error=detail)
        return None, spent, detail

    async def _prompt_with_restart(
        self,
        file_base: str,
        message: str,
        *,
        label: str,
        round_: int | None,
        timeout: float | None,
        outcome: Outcome,
        classify_unusable: bool,
        context: str,
    ) -> str:
        spec = self.members.spec_for(file_base)
        who = self.members.display_for(file_base)
        detail = "no answer"
        restarted = False
        continues_spent = 0
        nudges_spent = 0
        provider_refused = False  # the provider refused a prompt this ask spent before its first restart
        unusable = classify_unusable and self.prompts.get(file_base, 0) == 0  # the seat had spent no prompt before this ask
        nudged_for: spawn.Member | None = None  # the member this ask already nudged: a restarted seat is a fresh session
        while True:  # one restart at most: once it has landed, the next failure gives up
            outcome.prompts += 1
            re_ask = False  # a replacement takes the next prompt: the tail must not race it with a restart
            try:
                member, answer = await self._prompt(file_base, message, timeout=timeout, label=label)
                while True:
                    # the aborted answer carries the chair's reason out; a settled one must not keep it
                    why = self._nudge_why.pop(file_base, None)
                    if answer.aborted:
                        detail = "aborted by the watchdog"
                        if why is not None and nudged_for is not member:
                            nudged_for = member
                            nudges_spent += 1
                            self.nudges[file_base] = self.nudges.get(file_base, 0) + 1
                            self.console.event("seat_nudged", member=label, **round_field(round_), reason=why, attempt=outcome.prompts)
                            self.console.say(f"{who}: the watchdog interrupted the turn — nudged ({why or 'no reason given'})")
                            outcome.prompts += 1
                            member, answer = await self._prompt(file_base, common.nudge_ask(why), timeout=timeout, label=label)
                            continue
                        if why is None and not restarted and await self._await_replacement(file_base, member):
                            self.console.event("ask_recontexted", member=label, **round_field(round_))
                            self.console.say(f"{who}: the watchdog restarted the seat — re-asking the full prompt in the replacement")
                            message = context
                            restarted = True
                            re_ask = True
                            break
                        if why is not None:
                            # the chair interrupted the same session twice: the ladder takes the restart path, carrying the second reason
                            detail = f"aborted by the watchdog: {why or 'no reason given'}"
                        break
                    if answer.errored:
                        detail = answer.error_message or f"stopReason: {answer.stop_reason or 'error'}"
                        self.console.event("provider_error", member=label, **round_field(round_), error=detail)
                        if not restarted:
                            provider_refused = True
                            continued, continues_spent, detail = await self._continue_ladder(
                                file_base, detail, member=member, who=who, label=label, round_=round_, timeout=timeout, outcome=outcome
                            )
                            if continued is not None:
                                if not continued.aborted:
                                    self.console.event(
                                        "provider_error_cleared",
                                        member=label,
                                        **round_field(round_),
                                        continues=continues_spent,
                                        error=detail,
                                    )
                                    self.console.say(f"{who}: the provider error cleared after {_continues_word(continues_spent)}")
                                    return continued.text
                                answer = continued  # the watchdog took a continue: settle it as an abort
                                continue
                            if self.members.members.get(file_base) is not member:
                                # the watchdog replaced the seat while the ladder waited: the replacement takes the
                                # re-ask in full, not a second restart
                                self.console.event("ask_recontexted", member=label, **round_field(round_))
                                self.console.say(
                                    f"{who}: the seat was replaced while the ladder waited — re-asking the full prompt in the replacement"
                                )
                                message = context
                                restarted = True
                                re_ask = True
                                break
                        break
                    return answer.text
            except (ChildGone, ProtocolError, TimeoutError, OSError) as error:
                error_text = str(error) or type(error).__name__
                if provider_refused:
                    # the provider error is the root; a death the ladder already named is not repeated
                    if error_text not in detail:
                        detail = f"{detail}; {error_text}"
                else:
                    detail = error_text
                self._nudge_why.pop(file_base, None)
            if re_ask:
                continue
            if restarted:
                spent = f"{_ladder_note(continues_spent, nudges_spent, restarted)} and one re-ask"
                raise self._give_up(who, spec, round_, detail, spent, unusable and provider_refused, self.prompts.get(file_base, 0))
            if nudged_for is not None:
                self.console.event("nudge_failed", member=label, **round_field(round_), reason=detail)
                self.console.say(f"{who}: the nudge did not take ({detail}) — one restart and one re-ask")
            else:
                self.console.event("ask_failed", member=label, **round_field(round_), error=detail)
                self.console.say(f"{who}: ask failed ({detail}) — one restart and one re-ask")
            try:
                await self.restart_member(file_base, why=detail)
            except Exception as restart_error:
                raise self._give_up(
                    who,
                    spec,
                    round_,
                    f"{detail}; the restart failed too: {restart_error}",
                    "",
                    unusable and provider_refused,
                    self.prompts.get(file_base, 0),
                ) from restart_error
            restarted = True
            if context != message:
                self.console.event("ask_recontexted", member=label, **round_field(round_))
                self.console.say(f"{who}: the restart wiped the seat's context — re-asking the full prompt, not the fragment")
                message = context

    async def _await_replacement(self, file_base: str, old: object, *, timeout: float = REPLACEMENT_WAIT_S) -> bool:
        """A bare abort is the watchdog's pre-restart signal: it owns the restart, so wait
        for the replacement to land instead of racing it with a second one. A restart that
        has failed leaves no replacement: give up then, not at the deadline."""
        deadline = time.monotonic() + timeout
        while True:
            current = self.members.members.get(file_base)
            if current is not old:
                return current is not None
            if self.closing or self.members.stopping:
                return False
            if file_base in self._restart_failed:
                return False
            if time.monotonic() >= deadline:
                return False
            await asyncio.sleep(0.05)

    async def _prompt(self, file_base: str, message: str, *, timeout: float | None, label: str) -> tuple[spawn.Member, Answer]:
        member = self.members.members.get(file_base)
        if member is None:
            raise ChildGone(f"{label}: no live child")
        self.in_flight[label] = file_base
        try:
            return member, await member.rpc.ask(message, timeout=timeout)
        finally:
            self.in_flight.pop(label, None)
            self.prompts[file_base] = self.prompts.get(file_base, 0) + 1

    async def abort_all(self) -> None:
        self.closing = True

        async def drop(member) -> None:
            with contextlib.suppress(Exception):
                await member.rpc.abort()

        members = list(self.members.members.values())
        if not members:
            return
        with contextlib.suppress(TimeoutError):
            async with asyncio.timeout(ABORT_ALL_BUDGET_S):
                await asyncio.gather(*(drop(member) for member in members))
