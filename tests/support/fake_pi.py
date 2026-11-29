#!/usr/bin/env python3
"""Offline member: a real child, real JSONL pipes, and no tokens spent.

The fake is deliberately dumb — canned JSON keyed on the prompt's first line — because every assertion is about the orchestrator's
behaviour around a member, not about what a member says.  It is a `pi --mode rpc` replacement in exactly four commands,
and it is reachable through the real launcher, so the namespaces, mounts, journal and sweep are all real in an "offline" test.

`FAKE_PI_SCRIPT` holds the behaviours to play out, applied in prompt order per member: a JSON list, or
`{"behaviours": [...]}`.  An entry answers the first prompt that contains its `"contains"` once the member has
reached its `"index"`.  Everything `scripted` and `reply_to` read is listed below — keep this table current when a key is
added, because a key it does not mention is a key a test author will not find:

{"contains": "Phase 0", "index": 0, "reply": {...} or "raw text", "text": "...", "wrap": true, "sidechain": true,
 "thinking": "...", "tools": [{"name": "read", "args": {}, "result": "...", "is_error": true}],
 "write": [{"path": "f.py", "text": "..."}],
 "events": [{"type": "compaction_start", "...": "..."}, {"sleep": 2}],
 "once": true, "sleep": 30, "stderr": "...", "retry": "overloaded", "die": 2, "stop_reason": "stop", "error_message": "...",
 "no_settle": true, "aborted": true}
"""

from __future__ import annotations

import json
import os
import sys
import threading
import time

#: restart-and-re-ask: an abort must interrupt whatever the fake is doing, the way it does a real pi.
STATE = {"abort": False}

DEFAULT_PHASE0 = {
    "findings": [{"claim": "the fake sees a bug", "severity": "major", "evidence": "fake_pi.py:1"}],
    "summary": "one finding",
    "open_questions": [],
}
DEFAULT_ROUND = {"positions": [], "new_items": [], "answers": [], "questions": [], "human_input": [], "signoff": True}
#: The chair's passes are asked for a shape of their own, and an empty one is what a chair with nothing to fold says.
DEFAULT_CHAIR: tuple[tuple[str, dict[str, object]], ...] = (
    ("# Deduplicate", {"groups": []}),
    ("# Fold the asks", {"groups": []}),
    ("# Consolidate the council's defaults", {"defaults": []}),
    ("# Compare the plans", {"agreed": [], "conflicts": [], "uncovered": []}),
    ("# Verify the stage's gate", {"ok": True, "ran": "the gate", "evidence": "ok"}),
)


def default_reply(prompt: str) -> dict[str, object]:
    """The canned answer for a prompt no script entry claimed."""
    if "Phase 0" in prompt:
        return dict(DEFAULT_PHASE0)
    for marker, shape in DEFAULT_CHAIR:
        if marker in prompt:
            return dict(shape)
    return dict(DEFAULT_ROUND)


def say(record: dict) -> None:
    sys.stdout.write(json.dumps(record) + "\n")
    sys.stdout.flush()


#: a `once` entry fires for one prompt only: consumed, and gone from later matches.
CONSUMED: set[int] = set()


def scripted(prompt: str, index: int):
    """The first script entry whose `contains` matches, or the index-default reply."""
    default = {"reply": default_reply(prompt)}
    raw = os.environ.get("FAKE_PI_SCRIPT")
    if not raw:
        return default
    try:
        script = json.loads(raw)
    except json.JSONDecodeError:
        return default
    entries = script if isinstance(script, list) else script.get("behaviours", [])
    for pos, entry in enumerate(entries):
        if pos in CONSUMED:
            continue
        if index >= int(entry.get("index", 0)) and (entry.get("contains") or "") in prompt:
            if entry.get("once"):
                CONSUMED.add(pos)
            return entry
    return default


def reply_to(prompt: str, index: int) -> None:
    entry = scripted(prompt, index)
    STATE["abort"] = False
    if entry.get("sleep"):
        # Poll the abort flag: a real pi stops mid-turn when the orchestrator aborts.
        deadline = time.monotonic() + float(entry["sleep"])
        while time.monotonic() < deadline and not STATE["abort"]:
            time.sleep(0.02)
        if STATE["abort"]:
            say({"type": "agent_settled", "aborted": True})
            return
    if entry.get("stderr"):
        sys.stderr.write(str(entry["stderr"]))
        sys.stderr.flush()
    if entry.get("retry"):
        say({"type": "auto_retry_start", "attempt": 1, "maxAttempts": 3, "errorMessage": entry.get("retry")})
    for item in entry.get("events") or []:
        # Raw records straight onto the pipe, in order; a `sleep` item waits, polling for abort.
        if "sleep" in item:
            deadline = time.monotonic() + float(item["sleep"])
            while time.monotonic() < deadline and not STATE["abort"]:
                time.sleep(0.02)
            if STATE["abort"]:
                say({"type": "agent_settled", "aborted": True})
                return
        else:
            say(item)
    for tool in entry.get("tools") or []:
        say({"type": "tool_execution_start", "toolName": tool.get("name", "read"), "args": tool.get("args") or {}})
        say(
            {
                "type": "tool_execution_end",
                "toolName": tool.get("name", "read"),
                "result": tool.get("result", ""),
                "isError": bool(tool.get("is_error")),
            }
        )
    for written in entry.get("write") or []:
        # A real file in the working directory: how a case proves nothing stands between a member and the project.
        with open(os.path.join(os.getcwd(), str(written.get("path") or "council-write.txt")), "w", encoding="utf-8") as handle:
            handle.write(str(written.get("text") or "written by the fake"))
    if entry.get("die"):
        os._exit(int(entry.get("die") or 1))
    body = entry.get("reply")
    if body is None:
        body = entry.get("text", "")
    text = body if isinstance(body, str) else json.dumps(body)
    if entry.get("wrap"):
        text = f"prose first\n\n```json\n{text}\n```\n"
    if entry.get("sidechain"):
        # A sub-agent's turn ends mid-ask; only `agent_settled` ends the answer.
        say(
            {
                "type": "agent_end",
                "isSidechain": True,
                "message": {"role": "assistant", "stopReason": "stop", "content": [{"type": "text", "text": "the sub-agent's turn"}]},
            }
        )
    blocks = [{"type": "text", "text": text}]
    if entry.get("thinking"):
        # A reasoning model thinks before it speaks, so the block arrives first and holds what it drafted there.
        blocks.insert(0, {"type": "thinking", "thinking": str(entry["thinking"])})
    say({"type": "message_start", "message": {"role": "assistant"}})
    say(
        {
            "type": "message_end",
            "message": {
                "role": "assistant",
                "stopReason": entry.get("stop_reason", "stop"),
                **({"errorMessage": entry["error_message"]} if entry.get("error_message") else {}),
                "content": blocks,
            },
        }
    )
    if not entry.get("no_settle"):
        say({"type": "agent_settled", "aborted": bool(entry.get("aborted"))})


#: written from the reader thread while the main thread may be answering a prompt.
_LOCK = threading.Lock()


def _read_stdin():
    """Yield prompt-shaped commands; answer `abort` the moment it arrives."""
    queue: list[str] = []
    done = threading.Event()

    def pump() -> None:
        for line in sys.stdin:
            try:
                command = json.loads(line)
            except json.JSONDecodeError:
                continue
            if command.get("type") in ("abort", "clear_queue"):
                if os.environ.get("FAKE_PI_SILENT_ABORT"):
                    continue
                STATE["abort"] = True
                with _LOCK:
                    say({"type": "response", "id": command.get("id"), "success": True, "data": {}})
                continue
            queue.append(line)
        done.set()

    threading.Thread(target=pump, daemon=True).start()
    while True:
        while queue:
            yield queue.pop(0)
        if done.is_set() and not queue:
            return
        time.sleep(0.01)


def main() -> int:
    """Four commands and nothing else, answered one JSON object per line."""
    if "--version" in sys.argv:  # config resolution probes this first
        print("fake-pi 0.0")
        return 0
    prompts = 0
    label = os.environ.get("FAKE_PI_LABEL", os.path.basename(sys.argv[0]))
    session = next((sys.argv[i + 1] for i in range(len(sys.argv) - 1) if sys.argv[i] == "--name"), label)
    reject = os.environ.get("FAKE_PI_REJECT_COMMANDS")
    if os.environ.get("FAKE_PI_UNKNOWN_EVENT"):
        say({"type": "the_dev_invented_this", "note": "an unknown event is data"})
    if os.environ.get("FAKE_PI_STARTLE"):
        sys.stderr.write(os.environ["FAKE_PI_STARTLE"])
        sys.stderr.flush()
    for line in _read_stdin():
        line = line.strip()
        if not line:
            continue
        try:
            command = json.loads(line)
        except json.JSONDecodeError:
            continue
        kind, request_id = command.get("type"), command.get("id")
        if reject:
            say({"type": "response", "id": request_id, "success": False, "error": f"unknown command {kind!r}"})
            continue
        if kind == "get_state":
            say(
                {
                    "type": "response",
                    "id": request_id,
                    "success": True,
                    "data": {"model": "fake/model", "thinkingLevel": "off", "sessionId": f"fake-{label}", "tools": ["read"]},
                }
            )
        elif kind in ("abort", "clear_queue"):
            pass  # the reader thread answered this one already
        elif kind == "prompt":
            index = prompts
            prompts += 1
            log = os.environ.get("FAKE_PI_ARGV")
            if log and index == 0:
                # The suite asserts the exec'd argv and counts prompts.
                with open(log, "a", encoding="utf-8") as handle:
                    handle.write(json.dumps({"argv": sys.argv[1:], "label": label}) + "\n")
            if prompts_log := os.environ.get("FAKE_PI_PROMPTS"):
                # The suite asserts what a member's prompt carried: one JSON line per prompt.
                with open(prompts_log, "a", encoding="utf-8") as handle:
                    handle.write(json.dumps({"member": session, "index": index, "message": str(command.get("message") or "")}) + "\n")
            say({"type": "response", "id": request_id, "success": True, "data": {"disposition": "accepted"}})
            reply_to(str(command.get("message") or ""), index)
            exit_after = os.environ.get("FAKE_PI_EXIT_AFTER")
            if exit_after and prompts >= int(exit_after):
                return 0
        else:
            say({"type": "response", "id": request_id, "success": False, "error": f"unknown command {kind!r}"})
    return 0


if __name__ == "__main__":
    sys.exit(main())
