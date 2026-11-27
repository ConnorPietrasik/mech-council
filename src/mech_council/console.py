from __future__ import annotations

import json
import os
import sys
import time
from typing import BinaryIO, Iterable

from .cli import DEBUG


class Console:
    """The run's narration: the lines and events, printed as they happen.

    `capture` keeps a copy of both in memory for a reader — the tests read them back; a live
    run turns it off so the lists do not grow unbounded.
    """

    def __init__(self, *, run_dir: str | None = None, stream=None, verbosity: int = 0, capture: bool = True) -> None:
        self.stream = stream if stream is not None else sys.stdout
        self.events_path = os.path.join(run_dir, "events.jsonl") if run_dir and verbosity >= DEBUG else ""
        self._events: list[dict] = []
        self.lines: list[str] = []
        self.capture = capture
        self.started = time.monotonic()

    def say(self, text: str) -> None:
        if self.capture:
            self.lines.append(text)
        print(text, file=self.stream, flush=True)

    def note(self, text: str) -> None:
        self.say(f"note: {text}")

    def event(self, name: str, **fields) -> None:
        record = {"event": name, "at": round(time.monotonic() - self.started, 3), **fields}
        if self.capture:
            self._events.append(record)
            self.lines.append(f"[event] {name}")
        if self.events_path:
            with open(self.events_path, "a", encoding="utf-8", errors="backslashreplace") as handle:
                handle.write(json.dumps(record, ensure_ascii=False) + "\n")

    def events(self) -> list[dict]:
        return list(self._events)

    def duration(self) -> float:
        return round(time.monotonic() - self.started, 1)


class Transcripts:
    """The two sinks per member, in append mode."""

    def __init__(self, run_dir: str, level: str) -> None:
        self.run_dir = run_dir
        self.level = level
        self.agents_dir = os.path.join(run_dir, "agents")
        self._raw: dict[str, BinaryIO] = {}
        self._err: dict[str, BinaryIO] = {}
        self.bytes_written = 0
        self.stderr_bytes = 0

    def transcript_path(self, file_base: str) -> str:
        return os.path.join(self.agents_dir, f"{file_base}.transcripts.jsonl")

    def stderr_path(self, file_base: str) -> str:
        return os.path.join(self.agents_dir, f"{file_base}.stderr.txt")

    def sink_claim(self) -> str:
        """What the report header may say about these sinks."""
        if self.bytes_written:
            return f"verbatim stream written: {self.bytes_written} bytes, under `agents/`"
        return "stderr only, under `agents/`" if self.stderr_bytes else ""

    def close(self) -> None:
        for handle in list(self._raw.values()) + list(self._err.values()):
            try:
                handle.close()
            except OSError:
                pass
        self._raw.clear()
        self._err.clear()

    def close_bases(self, bases: Iterable[str]) -> None:
        """Close one roster's sinks, leaving the other crews' streams open: the crews share these sinks."""
        wanted = set(bases)
        for table in (self._raw, self._err):
            for key in list(table):
                if key in wanted:
                    try:
                        table.pop(key).close()
                    except OSError:
                        pass


class MemberSinks:
    def __init__(self, manager: Transcripts, file_base: str) -> None:
        self.manager = manager
        self.file_base = file_base

    def append_raw(self, chunk: bytes) -> None:
        if self.manager.level != "full":
            return
        handle = self.manager._raw.get(self.file_base)
        if handle is None:
            os.makedirs(self.manager.agents_dir, exist_ok=True)
            handle = open(self.manager.transcript_path(self.file_base), "ab")
            self.manager._raw[self.file_base] = handle
        handle.write(chunk)
        self.manager.bytes_written += len(chunk)

    def append_stderr(self, chunk: bytes) -> None:
        handle = self.manager._err.get(self.file_base)
        if handle is None:
            os.makedirs(self.manager.agents_dir, exist_ok=True)
            handle = open(self.manager.stderr_path(self.file_base), "ab")
            self.manager._err[self.file_base] = handle
        handle.write(chunk)
        self.manager.stderr_bytes += len(chunk)
