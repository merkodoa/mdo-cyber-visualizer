"""Time-stamped JSON Lines log of every pipeline stage, used for the evaluation (FR11).

Each record has ``wall`` (real time), ``mono`` (seconds, for latency), ``op``
(scenario time) and ``event``: run, alert, status, function, cot or connection.
"""

from __future__ import annotations

import datetime as dt
import json
import time
from pathlib import Path
from typing import Any


def _iso(t: dt.datetime) -> str:
    return t.astimezone(dt.timezone.utc).isoformat(timespec="milliseconds").replace("+00:00", "Z")


class EventLog:
    """Writes one line per event; with path=None the records are only kept in memory."""

    def __init__(self, path: str | Path | None = None):
        self.records: list[dict[str, Any]] = []
        self._file = None
        if path is not None:
            path = Path(path)
            path.parent.mkdir(parents=True, exist_ok=True)
            self._file = path.open("w", encoding="utf-8", buffering=1)  # a crash loses at most one line

    def write(self, event: str, op: dt.datetime | None = None, **fields: Any) -> None:
        record = {"wall": _iso(dt.datetime.now(dt.timezone.utc)), "mono": round(time.perf_counter(), 6),
                  "op": _iso(op) if op else None, "event": event, **fields}
        if self._file is None:
            self.records.append(record)
        else:
            self._file.write(json.dumps(record, ensure_ascii=False) + "\n")

    def close(self) -> None:
        if self._file is not None:
            self._file.close()
