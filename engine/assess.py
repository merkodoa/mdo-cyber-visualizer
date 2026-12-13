"""Run a scenario through the fusion engine offline and print the resulting picture.

Compares the unit statuses with the ground truth in the timeline ("expected") and
returns exit code 1 on any mismatch. Nothing is sent to the TAK server.

Usage:
    python -m engine.assess scenarios/demo_timeline.yaml          # picture at every checkpoint
    python -m engine.assess scenarios/demo_timeline.yaml --at 50  # picture at t = 50 s only
"""

from __future__ import annotations

import argparse
import datetime as dt
import sys
from pathlib import Path
from typing import Iterable

from engine.config import DEFAULT_PATH, load_config
from engine.indicators import FunctionIndicators, IndicatorEngine, MissionPicture
from engine.model import Alert, Incident
from engine.propagation import FusionEngine, FusionState
from engine.scenario import Scenario, load_scenario

START = dt.datetime(2026, 12, 1, 13, 15, tzinfo=dt.timezone.utc)  # time of the thesis example


def merge_alerts(alerts: Iterable[Alert]) -> list[Incident]:
    """Merge renewing alerts on the same asset and effect into incidents.

    Minimal version for offline runs; the correlation window and the confidence
    filter (FR4) belong to the ingestion component (phase 3).
    """
    incidents: list[Incident] = []
    current: dict[tuple, Incident] = {}
    for a in sorted(alerts, key=lambda a: a.timestamp):
        expires = a.timestamp + dt.timedelta(seconds=a.ttl)
        i = current.get((a.target_asset, a.effect))
        if i is not None and a.timestamp < i.expires_at:
            i.severity, i.confidence = max(i.severity, a.severity), max(i.confidence, a.confidence)
            i.last_seen, i.expires_at = a.timestamp, max(i.expires_at, expires)
            i.alert_ids.append(a.alert_id)
        else:
            i = Incident(a.target_asset, a.effect, a.severity, a.confidence, a.timestamp, a.timestamp,
                         expires, [a.alert_id], a.technique, a.geo)
            current[i.key] = i
            incidents.append(i)
    return incidents


def replay(sc: Scenario, cfg, times: Iterable[float]):
    """Yield (t, FusionState, MissionPicture) for the requested times.

    The engine is updated at every alert and expiry in between, as it would be live,
    because hysteresis makes the status depend on its history.
    """
    fusion = FusionEngine(sc.topology, cfg)
    indicators = IndicatorEngine(sc.topology, sc.h_hour, cfg.hysteresis)
    wanted = set(times)
    steps = wanted | {a.t for a in sc.alerts} | {a.t + a.alert.ttl for a in sc.alerts}
    for t in sorted(s for s in steps if s <= max(wanted, default=0.0)):
        now = sc.start + dt.timedelta(seconds=t)
        state = fusion.update(merge_alerts(a.alert for a in sc.alerts if a.t <= t), now)
        picture = indicators.update(state)
        if t in wanted:
            yield t, state, picture


def _function_line(r: FunctionIndicators) -> str:
    f = r.function
    text = f"{f.id} {f.name:<9}{r.capability:>5.0%} (min {f.min_capability:.0%}) {'BELOW' if r.below else 'ok':<6}"
    if r.below:
        text += "TTMI " + (f"{r.ttmi.total_seconds() / 60:.0f} min" if r.ttmi is not None else "n/a")
    if r.restoration_at:
        text += f"  restoration {r.restoration_at:%H:%M}{' (too late)' if r.late else ''}"
    if r.observed_at:
        text += f"  as of {r.observed_at:%H:%M:%S}"
    return text


def print_picture(t: float, state: FusionState, picture: MissionPicture) -> None:
    print(f"\n=== t={t:g} s  ({state.at:%H:%M:%S})  MFCR {picture.met}/{len(picture.functions)}")
    print("  " + "  ".join(f"{n}={s.value}({state.degradation[n]:.3f})" for n, s in sorted(state.statuses.items())))
    for r in picture.functions:
        print("  " + _function_line(r))
    for p in state.priorities:
        print(f"  priority {p.score:.2f}  {p.task} <- {p.asset}")


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("timeline", type=Path)
    ap.add_argument("--at", type=float, help="show only this time (seconds from the scenario start)")
    ap.add_argument("--config", type=Path, default=DEFAULT_PATH)
    args = ap.parse_args(argv)

    cfg, sc = load_config(args.config), load_scenario(args.timeline, start=START)
    expected = {c.t: c.statuses for c in sc.expected}
    times = [args.at] if args.at is not None else list(expected)
    checked = wrong = 0
    for t, state, picture in replay(sc, cfg, times):
        print_picture(t, state, picture)
        for unit, want in expected.get(t, {}).items():
            checked += 1
            if state.statuses[unit] is not want:
                wrong += 1
                print(f"  [x] {unit}: expected {want.value}, computed {state.statuses[unit].value}")
    if checked:
        print(f"\n[{'x' if wrong else '+'}] {checked - wrong}/{checked} unit statuses match the ground truth")
    return 1 if wrong else 0


if __name__ == "__main__":
    sys.exit(main())
