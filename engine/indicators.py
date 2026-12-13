"""Mission-function indicators shown to the commander (thesis Sec. mf-indicators).

FR12 remaining capability against the commander's minimum, FR13 Time to Mission
Impact, FR14 estimated restoration, FR15 mission function continuity rate,
FR16 data age.
"""

from __future__ import annotations

import datetime as dt
from dataclasses import dataclass

import networkx as nx

from engine.effects import EFFECTS, direct_degradation
from engine.model import DecisionPoint, MissionFunction
from engine.propagation import EPS, FusionState
from engine.topology import mission_functions


@dataclass(frozen=True)
class FunctionIndicators:
    function: MissionFunction
    capability: float  # c_f = 1 - d_f
    below: bool  # capability under the commander's minimum (with hysteresis)
    decision_point: DecisionPoint | None  # next one; None if continuous or none left
    ttmi: dt.timedelta | None  # only for functions below their minimum
    restoration_at: dt.datetime | None  # None if unaffected or no estimate exists
    late: bool  # not expected to recover before it is needed
    causes: tuple[str, ...]  # attacked assets
    observed_at: dt.datetime | None  # "as of"; None if nothing was ever reported

    def data_age(self, now: dt.datetime) -> dt.timedelta | None:
        return None if self.observed_at is None else now - self.observed_at


@dataclass(frozen=True)
class MissionPicture:
    at: dt.datetime
    functions: tuple[FunctionIndicators, ...]  # most urgent first
    crossed: tuple[str, ...]  # ids of functions that crossed their minimum in this update

    @property
    def met(self) -> int:
        return sum(not f.below for f in self.functions)

    @property
    def mfcr(self) -> float:
        """Share of mission functions at or above their minimum capability."""
        return self.met / len(self.functions) if self.functions else 1.0

    def __getitem__(self, function_id: str) -> FunctionIndicators:
        return next(f for f in self.functions if f.function.id == function_id)


def next_decision_point(f: MissionFunction, h_hour: dt.datetime,
                        now: dt.datetime) -> tuple[DecisionPoint | None, dt.datetime | None]:
    """Next decision point and the time the function is needed (now, if already inside a window)."""
    if f.continuous:
        return None, now
    for p in f.decision_points:  # sorted by start
        if h_hour + dt.timedelta(minutes=p.end_min) >= now:
            return p, max(now, h_hour + dt.timedelta(minutes=p.start_min))
    return None, None


class IndicatorEngine:
    """Computes the indicators for each FusionState; keeps threshold state and data age."""

    def __init__(self, g: nx.DiGraph, h_hour: dt.datetime, hysteresis: float):
        self.h_hour, self.hysteresis = h_hour, hysteresis
        self.functions = mission_functions(g)
        self._upstream = {f.id: nx.ancestors(g, f.node_id) | {f.node_id} for f in self.functions}
        self._below = {f.id: False for f in self.functions}
        self._observed: dict[str, dt.datetime] = {}

    def update(self, state: FusionState) -> MissionPicture:
        rows, crossed = [], []
        for f in self.functions:
            capability = 1.0 - state.degradation[f.node_id]
            # Same hysteresis as for statuses: restored only above the minimum plus the margin
            # (capped at full capability, otherwise a high minimum could never be met again).
            limit = min(1.0, f.min_capability + self.hysteresis) if self._below[f.id] else f.min_capability
            below = capability < limit - EPS
            if below != self._below[f.id]:
                self._below[f.id] = below
                crossed.append(f.id)

            causes = tuple(sorted(state.causes[f.node_id]))
            # Only the attacks that determine the status refresh its "as of" time, so that
            # unrelated low-impact alerts cannot make an old status look current.
            seen = [i.last_seen for i in state.incidents if i.asset in causes]
            if seen:
                self._observed[f.id] = max([*seen, self._observed.get(f.id, seen[0])])

            point, needed_at = next_decision_point(f, self.h_hour, state.at)
            restoration = self._restoration(f, state)
            rows.append(FunctionIndicators(
                function=f,
                capability=capability,
                below=below,
                decision_point=point,
                ttmi=needed_at - state.at if below and needed_at is not None else None,
                restoration_at=restoration,
                late=below and needed_at is not None and restoration is not None and restoration > needed_at,
                causes=causes,
                observed_at=self._observed.get(f.id),
            ))
        # Below the minimum first, then by time to impact; functions without a further
        # decision point come after those that are still needed.
        rows.sort(key=lambda r: (not r.below, r.ttmi is None, r.ttmi or dt.timedelta(0), r.function.id))
        return MissionPicture(state.at, tuple(rows), tuple(crossed))

    def _restoration(self, f: MissionFunction, state: FusionState) -> dt.datetime | None:
        """Detection time + r(e); the latest estimate if several incidents affect the function."""
        estimates = []
        for i in state.incidents:
            r = EFFECTS[i.effect].restoration_s
            if (r is not None and i.asset in self._upstream[f.id]
                    and direct_degradation(i.effect, i.severity, i.confidence) > EPS):
                estimates.append(i.first_seen + dt.timedelta(seconds=r))
        return max(estimates, default=None)
