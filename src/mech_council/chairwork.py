from __future__ import annotations

from .asks import AskLost
from .config import Council
from .console import Console
from .prompts.brief import Brief
from .sandbox.mount import WATCHDOG_PASS_TIMEOUT_S


class ChairUnusable(Exception):
    def __init__(self, phase: str, round_: int, detail: str) -> None:
        super().__init__(f"the chair's {phase} pass failed in round {round_}: {detail}")
        self.phase, self.round, self.detail = phase, round_, detail


class Chair:
    def __init__(self, council: Council, lanes, console: Console, brief: Brief) -> None:
        self.council = council
        self.lanes = lanes
        self.console = console
        self.brief = brief

    async def merge(self, listing: str, *, round_: int) -> dict:
        message = self.brief.merge(mode=self.council.mode, listing=listing, goal=self.council.goal)
        return await self._publication(message, kind="merge", phase="merge", round_=round_)

    async def merge_questions(self, listing: str, *, round_: int) -> dict:
        return await self._publication(self.brief.ask_merge(listing), kind="asks", phase="asks", round_=round_)

    async def note_merge(self, listing: str, *, round_: int) -> dict:
        return await self._publication(self.brief.note_merge(listing), kind="notes", phase="notes", round_=round_)

    async def default_pass(self, listing: str, *, round_: int) -> dict:
        return await self._publication(self.brief.default_pass(listing), kind="defaults", phase="defaults", round_=round_)

    async def compare(self, listing: str, *, round_: int) -> dict:
        message = self.brief.comparison(listing=listing, goal=self.council.goal)
        return await self._publication(message, kind="compare", phase="compare", round_=round_)

    async def direction(self, listing: str, *, round_: int) -> dict:
        message = self.brief.direction(listing=listing, goal=self.council.goal)
        return await self._publication(message, kind="direction", phase="direction", round_=round_)

    async def structure(self, message: str, *, round_: int) -> dict:
        """The implement run's chair structuring and classification passes: the message is already brief."""
        return await self._publication(message, kind="structure", phase="structure", round_=round_)

    async def pick(self, message: str, *, round_: int) -> dict:
        """The implement run's chair picking a direction the rules did not adopt: the message is already brief."""
        return await self._publication(message, kind="pick", phase="pick", round_=round_)

    async def gate_check(self, message: str, *, round_: int) -> dict:
        """The run's chair verifying a gate — a stage's or a finding's: the reply must carry an explicit `ok`."""
        return await self._publication(message, kind="gate_check", phase="gate_check", round_=round_)

    async def _publication(self, message: str, *, kind: str, phase: str, round_: int) -> dict:
        refusal = "no JSON object"
        for attempt in (0, 1):
            try:
                outcome = await self.lanes.ask_chair(
                    message,
                    round_=round_,
                    phase=phase,
                    kind=kind,
                    timeout=self.council.chair_timeout_sec,
                    classify_unusable=(attempt == 0 and round_ == 0),
                )
            except AskLost as failure:
                # a lost chair fails the pass exactly like an unreadable one
                raise ChairUnusable(phase, round_, failure.detail) from failure
            if not outcome.rejected and outcome.data is not None:
                return outcome.data.data
            refusal = "; ".join(outcome.errors) or "no JSON object"
            if attempt == 0:
                self.console.event("chair_unreadable", phase=phase, round=round_, reason=refusal, restart=True)
                self.console.say(f"chair {phase} pass unreadable ({refusal}) — a digest, then a restart, then one re-run")
                await self.digest(self.lanes.digest())
                # a borrowed crew's chair is crew-suffixed; `chair` alone would name the run's own
                await self.lanes.restart_member(self.council.chair.file_base, why=f"unreadable {phase} pass")
        raise ChairUnusable(phase, round_, f"{refusal} — unreadable after repair re-asks, a digest, a restart and one re-run")

    async def digest(self, rows: list[dict]) -> dict | None:
        if not rows:
            return None
        self.console.event(
            "watchdog_pass",
            agents=[row["agent"] for row in rows],
            tools=[row.get("tool_name") or "" for row in rows],
            compacting=[bool(row.get("compacting")) for row in rows],
            elapsed=[row["elapsed"] for row in rows],
            idle=[row["idle"] for row in rows],
        )
        self.console.say(_digest_line(rows, self.council.roster_names))
        message = self.brief.watchdog(rows, mode=self.council.mode)
        try:
            outcome = await self.lanes.ask_chair(message, round_=None, phase="digest", kind="watchdog", timeout=WATCHDOG_PASS_TIMEOUT_S)
        except Exception as failure:
            self.console.event("watchdog_pass_failed", error=str(failure))
            return None
        if outcome.rejected or outcome.data is None:
            self.console.event("watchdog_keep_all", reason="; ".join(outcome.errors) or "no JSON object")
            self.console.say("watchdog: the chair's pass was unreadable after both repair re-asks — every agent is kept")
            return None
        return outcome.data.data


def _digest_line(rows: list[dict], names: dict[str, str]) -> str:
    from .render.text import name_of

    parts = "; ".join(
        f"{name_of(row['agent'], names)} compacting {row['idle']:.0f}s"
        if row.get("compacting")
        else f"{name_of(row['agent'], names)} {row.get('tool_name') or 'no tool'} {row['idle']:.0f}s idle"
        for row in rows
    )
    return f"watchdog: chair pass over {parts}"
