"""Evaluate scenarios: functional correctness and alert reduction (thesis chapter 5).

    python -m engine.evaluate                       # every scenarios/eval_*.yaml
    python -m engine.evaluate scenarios/demo_timeline.yaml

Alert reduction (NFR3, Eq. alert-reduction): R = 1 - N_changes / N_alerts, where
N_alerts counts the raw alerts ingested and N_changes the status changes that the
commander has to notice: changes of a unit's status (colour of its ring) plus
crossings of a mission function's minimum capability, in either direction.
Map details that follow from them (icons, lines, labels, timers) are not counted.
GeoChat notifications are reported separately.

Nothing is sent to the TAK server. Exit code 1 if a unit status differs from the
ground truth or R is below the target.
"""

from __future__ import annotations

import argparse
import datetime as dt
import sys
import time
from collections import Counter
from dataclasses import dataclass
from pathlib import Path

from engine.alerts import alert_to_dict
from engine.assess import H_HOUR
from engine.config import DEFAULT_PATH, EngineConfig, load_config
from engine.eventlog import EventLog
from engine.main import Pipeline
from engine.model import Layer
from engine.scenario import Scenario, load_scenario

ROOT = Path(__file__).resolve().parent.parent
TARGET = 0.9  # NFR3


@dataclass(frozen=True)
class Result:
    scenario: str
    duration_s: float
    alerts: int
    outcomes: dict[str, int]  # what happened to the alerts: opened, merged, ...
    effects: tuple[str, ...]
    unit_changes: int
    function_crossings: int
    notifications: int
    checked: int  # ground-truth statuses compared
    wrong: tuple[str, ...]
    max_update_ms: float  # longest processing of one update (ingestion to CoT), offline

    @property
    def changes(self) -> int:
        return self.unit_changes + self.function_crossings

    @property
    def reduction(self) -> float:
        return 1.0 - self.changes / self.alerts if self.alerts else 0.0

    @property
    def incidents(self) -> int:
        return self.outcomes.get("opened", 0)


def evaluate(sc: Scenario, cfg: EngineConfig) -> Result:
    """Replay the whole scenario, updating at every alert and expiry as the live engine does."""
    log = EventLog()
    pipeline = Pipeline(sc, cfg, log)
    expected = {c.t: c.statuses for c in sc.expected}
    pending = list(sc.alerts)
    # Up to the end of the scenario: incidents that would expire afterwards only because
    # the scenario stops sending alerts must not count as changes.
    steps = {0.0, *expected, *(a.t for a in pending), *(a.t + a.alert.ttl for a in pending)}
    steps = {s for s in steps if s <= sc.duration}
    notifications, wrong, slowest = 0, [], 0.0
    for t in sorted(steps):
        now = sc.start + dt.timedelta(seconds=t)
        began = time.perf_counter()
        while pending and pending[0].t <= t:
            pipeline.ingest(alert_to_dict(pending.pop(0).alert), now)
        messages = pipeline.update(now)
        slowest = max(slowest, time.perf_counter() - began)
        notifications += sum(m.kind == "chat" for m in messages)
        for unit, want in expected.get(t, {}).items():
            got = pipeline.fusion._statuses[unit]
            if got is not want:
                wrong.append(f"t={t:g} {unit}: expected {want.value}, computed {got.value}")
    units = {n for n, a in sc.topology.nodes(data=True) if a["layer"] == Layer.UNIT.value}
    records = log.records
    return Result(
        scenario=sc.name,
        duration_s=sc.duration,
        alerts=len(sc.alerts),
        outcomes=dict(Counter(r["outcome"] for r in records if r["event"] == "alert")),
        effects=tuple(sorted({a.alert.effect.value for a in sc.alerts})),
        unit_changes=sum(r["event"] == "status" and r["node"] in units for r in records),
        function_crossings=sum(r["event"] == "function" for r in records),
        notifications=notifications,
        checked=sum(len(s) for s in expected.values()),
        wrong=tuple(wrong),
        max_update_ms=slowest * 1000,
    )


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("timelines", type=Path, nargs="*")
    ap.add_argument("--config", type=Path, default=DEFAULT_PATH)
    args = ap.parse_args(argv)
    cfg = load_config(args.config)
    paths = args.timelines or sorted((ROOT / "scenarios").glob("eval_*.yaml"))
    results = [evaluate(load_scenario(p, h_hour=H_HOUR), cfg) for p in paths]

    print(f"{'scenario':<28}{'alerts':>7}{'incid.':>7}{'units':>6}{'MF':>4}{'chat':>5}{'R':>8}  ground truth  max update")
    failed = False
    for r in results:
        ok = not r.wrong and r.reduction >= TARGET
        failed |= not ok
        print(f"{r.scenario:<28}{r.alerts:>7}{r.incidents:>7}{r.unit_changes:>6}{r.function_crossings:>4}"
              f"{r.notifications:>5}{r.reduction:>8.1%}  {r.checked - len(r.wrong):>3}/{r.checked:<3}"
              f"        {r.max_update_ms:6.1f} ms  {'ok' if ok else 'FAIL'}")
        for w in r.wrong:
            print(f"    [x] {w}")
    total_alerts = sum(r.alerts for r in results)
    total_changes = sum(r.changes for r in results)
    if len(results) > 1 and total_alerts:
        print(f"{'all':<28}{total_alerts:>7}{sum(r.incidents for r in results):>7}"
              f"{sum(r.unit_changes for r in results):>6}{sum(r.function_crossings for r in results):>4}"
              f"{sum(r.notifications for r in results):>5}{1 - total_changes / total_alerts:>8.1%}")
    print(f"\nR = 1 - (unit status changes + mission-function crossings) / alerts; target >= {TARGET:.0%} (NFR3)")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
