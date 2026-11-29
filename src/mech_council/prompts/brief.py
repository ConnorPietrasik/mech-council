from __future__ import annotations

from ..render import docket as docket_render
from . import common


class Brief:
    def __init__(self, *, mode: str, project: str, in_place: bool = False, human: str = "blocking") -> None:
        self.mode = mode
        self.project = project
        self.in_place = in_place
        self.human = human

    def phase0(self, *, mode: str, goal: str | None, project: str) -> str:
        return common.phase0_briefing(
            mode=mode or self.mode, goal=goal, project=project or self.project, in_place=self.in_place, human=self.human
        )

    def round(self, *, mode: str, goal: str | None, project: str, me: str, docket: str, phase0_summary: str) -> str:
        summary = f"## Your phase 0 summary\n\n{phase0_summary}\n" if phase0_summary else ""
        return common.round_briefing(
            mode=mode or self.mode,
            goal=goal,
            project=project or self.project,
            me=me,
            docket=docket,
            phase0_summary=summary,
            in_place=self.in_place,
            human=self.human,
        )

    def docket(self, docket, viewer: str) -> str:
        return docket_render.render(docket, viewer)

    def gap(self, chunk: list[str], *, deliberate: bool, reason: str) -> str:
        return common.gap_ask(chunk, reason=reason, deliberate=deliberate)

    def defense(self, item_id: str, challenges: list[dict], question: str) -> str:
        return common.defense_ask(item_id, challenges, question)

    def peer_pass(self, listing: str) -> str:
        return common.peer_pass_task(listing, self.mode, self.human)

    def merge(self, *, mode: str, listing: str, goal: str | None = None) -> str:
        return common.merge_task(mode or self.mode, listing, goal)

    def ask_merge(self, listing: str) -> str:
        return common.ask_merge_task(listing, self.human)

    def note_merge(self, listing: str) -> str:
        return common.note_merge_task(listing)

    def default_pass(self, listing: str) -> str:
        return common.default_task(listing)

    def comparison(self, *, listing: str, goal: str | None = None) -> str:
        return common.comparison_task(listing, goal, self.human)

    def direction(self, *, listing: str, goal: str | None = None) -> str:
        return common.direction_task(listing, goal, self.human)

    def watchdog(self, rows: list[dict], *, mode: str = "") -> str:
        return common.watchdog_task(render_digest(rows))


def render_digest(rows: list[dict]) -> str:
    lines = []
    for row in rows:
        nudged = f" · interrupted {row['nudges']} time(s) this session" if row.get("nudges") else ""
        if row.get("compacting"):
            # its last tool's args are stale: showing them reads as a hung tool call
            lines.append(
                f"- {row['agent']}: compacting · "
                f"{row['idle']:.0f}s since the last event · {row['elapsed']:.0f}s in this ask · "
                f"{row['events']} event(s){nudged}"
            )
            continue
        lines.append(
            f"- {row['agent']}: {row.get('tool_name') or 'no tool call yet'} (last event: {row.get('last_event') or 'none'}) · "
            f"{row['idle']:.0f}s since the last event · {row['elapsed']:.0f}s in this ask · "
            f"{row['events']} event(s){nudged}\n"
            f"    args: {row.get('last_tool_full') or row['last_tool'] or '(none)'}"
        )
    return "\n".join(lines)
