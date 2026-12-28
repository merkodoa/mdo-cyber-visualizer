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
from engine.ingest import Ingestor
from engine.propagation import FusionEngine, FusionState
from engine.recommend import Recommendation, Recommender
from engine.scenario import Scenario, load_scenario

H_HOUR = dt.datetime(2026, 12, 1, 12, 0, tzinfo=dt.timezone.utc)  # H-hour of the thesis example
START = H_HOUR + dt.timedelta(minutes=75)  # start of the reference scenario (13:15)


def replay(sc: Scenario, cfg, times: Iterable[float]):
    """Yield (t, FusionState, MissionPicture) for the requested times.

    The engine is updated at every alert and expiry in between, as it would be live,
    because hysteresis makes the status depend on its history.
    """
    ingestor = Ingestor(sc.topology, cfg)
    fusion = FusionEngine(sc.topology, cfg)
    indicators = IndicatorEngine(sc.topology, sc.h_hour, cfg.hysteresis)
    wanted, pending = set(times), list(sc.alerts)
    steps = wanted | {a.t for a in sc.alerts} | {a.t + a.alert.ttl for a in sc.alerts}
    for t in sorted(s for s in steps if s <= max(wanted, default=0.0)):
        now = sc.start + dt.timedelta(seconds=t)
        while pending and pending[0].t <= t:
            ingestor.accept(pending.pop(0).alert)
        state = fusion.update(ingestor.active(now), now)
        picture = indicators.update(state)
        if t in wanted:
            yield t, state, picture


def _function_line(r: FunctionIndicators) -> str:
    f = r.function
    text = f"{f.id} {f.name:<9}{r.capability:>5.0%} (min {f.min_capability:.0%}) {'BELOW' if r.below else 'ok':<6}"
    if r.below:
        text += "TTMI " + (f"{r.ttmi.total_seconds() / 60:.0f} min" if r.ttmi is not None else "n/a")
    if r.restoration_at:
        days = (r.restoration_at.date() - H_HOUR.date()).days
        text += f"  restoration {r.restoration_at:%H:%M}{f' +{days}d' if days > 0 else ''}{' (too late)' if r.late else ' (in time)' if r.ttmi is not None else ''}"
    if r.observed_at:
        text += f"  as of {r.observed_at:%H:%M:%S}"
    return text


def _advice_line(rec: Recommendation) -> str:
    def show(o) -> str:
        return f"{o.alternative.id} {o.capability:.0%} {o.verdict.value}"
    return f"  -> {show(rec.best) if rec.best else 'none'}" + "".join(f" | {show(o)}" for o in rec.others)


def print_picture(t: float, state: FusionState, picture: MissionPicture, advice: dict[str, Recommendation]) -> None:
    print(f"\n=== t={t:g} s  ({state.at:%H:%M:%S})  MFCR {picture.met}/{len(picture.functions)}")
    print("  " + "  ".join(f"{n}={s.value}({state.degradation[n]:.3f})" for n, s in sorted(state.statuses.items())))
    for r in picture.functions:
        print("  " + _function_line(r))
        if r.function.id in advice:
            print("      " + _advice_line(advice[r.function.id]))
    for p in state.priorities:
        print(f"  priority {p.score:.2f}  {p.task} <- {p.asset}")


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("timeline", type=Path)
    ap.add_argument("--at", type=float, help="show only this time (seconds from the scenario start)")
    ap.add_argument("--config", type=Path, default=DEFAULT_PATH)
    args = ap.parse_args(argv)

    cfg, sc = load_config(args.config), load_scenario(args.timeline, h_hour=H_HOUR)
    expected = {c.t: c.statuses for c in sc.expected}
    times = [args.at] if args.at is not None else list(expected)
    recommender = Recommender(sc.topology, sc.h_hour)
    checked = wrong = 0
    for t, state, picture in replay(sc, cfg, times):
        print_picture(t, state, picture, recommender.recommend(state, picture))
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
