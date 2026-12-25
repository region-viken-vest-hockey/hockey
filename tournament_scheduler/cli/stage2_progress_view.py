"""Live, plain-text view of Stage 2 calendar collection for any command that runs it.

Reads the persisted progress snapshot and writes to stderr, so ``--json`` output on
stdout stays clean. It shows one line when a source finishes and a short status line
while sources are slow. It reports progress only; the Stage 2 result decides whether a
source can be trusted.
"""

from __future__ import annotations

import sys
import threading
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, TextIO

from ..pipeline.stage2_progress import (
    SOURCE_ACTIVE,
    SOURCE_BLOCKED,
    SOURCE_CACHED,
    SOURCE_COMPLETED,
    SOURCE_FAILED,
    read_stage2_progress,
)

_OUTCOMES = {
    SOURCE_COMPLETED: "done",
    SOURCE_CACHED: "from cache",
    SOURCE_BLOCKED: "BLOCKED",
    SOURCE_FAILED: "FAILED",
}
_REASON_LIMIT = 160


class ProgressLines:
    """Turns successive snapshots into the lines that are new since the last one."""

    def __init__(self, previous: dict[str, Any] | None, *, status_every_s: float) -> None:
        previous = previous or {}
        self._run = previous.get("started_at")
        self._updated_at = previous.get("updated_at")
        self._seen = {source["name"]: _key(source) for source in previous.get("sources") or []}
        self._status_every_s = status_every_s
        self._last_line_at = 0.0

    def update(self, snapshot: dict[str, Any] | None, *, now: datetime) -> list[str]:
        if snapshot is None or (not self._last_line_at and snapshot.get("updated_at") == self._updated_at):
            return []  # nothing written since this view started
        if snapshot.get("started_at") != self._run:
            self._run, self._seen = snapshot.get("started_at"), {}
        head = f"Calendars {snapshot['completed']}/{snapshot['total']}"
        lines: list[str] = []
        clock = now.timestamp()
        if not self._last_line_at:
            lines.append(f"{head}: fetching")
        for source in snapshot["sources"]:
            key = _key(source)
            if source["state"] in _OUTCOMES and self._seen.get(source["name"]) != key:
                lines.append(f"{head}: {_outcome(source)}")
            self._seen[source["name"]] = key
        active = [source for source in snapshot["sources"] if source["state"] == SOURCE_ACTIVE]
        if not lines and active and clock - self._last_line_at >= self._status_every_s:
            waiting = ", ".join(f"{_label(s)} ({_seconds_since(s.get('started_at'), now)} s)" for s in active)
            total = _seconds_since(snapshot.get("started_at"), now)
            lines.append(f"{head} after {total} s: still fetching {waiting}")
        if lines:
            self._last_line_at = clock
        return lines


def _key(source: dict[str, Any]) -> tuple[Any, Any]:
    return source["state"], source.get("attempt")


def _label(source: dict[str, Any]) -> str:
    attempt = int(source.get("attempt") or 0)
    return f"{source['name']}, attempt {attempt}" if attempt > 1 else str(source["name"])


def _outcome(source: dict[str, Any]) -> str:
    parts = [f"{_label(source)} {_OUTCOMES[source['state']]}"]
    if source["state"] in (SOURCE_COMPLETED, SOURCE_CACHED):
        parts.append(f"{source.get('event_count', 0)} events")
    elif reason := " ".join(str(source.get("block_reason") or "").split()):
        parts.append(reason[:_REASON_LIMIT])
    if source["state"] != SOURCE_CACHED:
        parts.append(f"{round(source.get('elapsed_s') or 0)} s")
    return ", ".join(parts)


def _seconds_since(started_at: Any, now: datetime) -> int:
    try:
        return max(0, round((now - datetime.fromisoformat(str(started_at))).total_seconds()))
    except ValueError:
        return 0


@contextmanager
def show_stage2_progress(
    work_dir: str | Path,
    *,
    stream: TextIO | None = None,
    poll_s: float = 0.5,
    status_every_s: float = 15.0,
) -> Iterator[None]:
    """Show progress for the Stage 2 run inside this block, including its last state."""

    directory = Path(work_dir)
    lines = ProgressLines(read_stage2_progress(directory), status_every_s=status_every_s)
    done = threading.Event()

    def show() -> None:
        try:
            for line in lines.update(read_stage2_progress(directory), now=datetime.now(tz=UTC)):
                print(line, file=stream or sys.stderr, flush=True)
        except (OSError, ValueError, KeyError, TypeError):
            pass  # progress is a courtesy: a closed stream must not fail the scrape

    def poll() -> None:
        while not done.wait(poll_s):
            show()

    worker = threading.Thread(target=poll, name="stage2-progress", daemon=True)
    worker.start()
    try:
        yield
    finally:
        done.set()
        worker.join()
        show()


__all__ = ["ProgressLines", "show_stage2_progress"]
