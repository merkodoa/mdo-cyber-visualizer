"""Recommend alternatives for mission functions below their minimum (thesis FR18).

The planning staff lists the available means once (``alternatives`` in the topology):
which share of a mission function each one provides, how long it takes to set up and
what it depends on. Which of them helps depends on the current attacks, so it is not
stored in the scenario but evaluated at every update:

1. Effective capability: provides * (1 - d), where d is the degradation inherited from
   the alternative's own dependencies with the same noisy-OR rule as in the graph. A
   means that shares an attacked asset with the lost function therefore loses its value.
2. Timing: it should be ready before the function is needed. For a time window it still
   helps if it is ready before the window closes. If the function is needed now
   (continuous, or inside a window), it is used as soon as it is ready.
3. Ranking: alternatives that reach the commander's minimum in time come first, then
   those that reach it after the window has opened, then partial ones that are still
   better than what is left. Ties: higher capability, shorter preparation.

The engine only advises: the capability of the function does not change until the
commander acts. All rules are explicit, and every rejected alternative has a reason.
"""

from __future__ import annotations

import datetime as dt
from dataclasses import dataclass
from enum import Enum

import networkx as nx

from engine.indicators import FunctionIndicators, MissionPicture
from engine.model import Alternative
from engine.propagation import EPS, FusionState


class Verdict(str, Enum):
    ADEQUATE = "adequate"  # reaches the minimum in time
    DELAYED = "delayed"  # reaches the minimum, but only after the window has opened
    PARTIAL = "partial"  # better than the current capability, but below the minimum
    LATE = "late"  # not ready before the function is needed (or the window closes)
    AFFECTED = "affected"  # would reach the minimum, but its own dependencies are attacked
    INSUFFICIENT = "insufficient"  # not better than what is left of the function


@dataclass(frozen=True)
class Option:
    alternative: Alternative
    capability: float  # effective share of the function under the current attacks
    verdict: Verdict
    ready_at: dt.datetime  # if it is ordered now
    start_by: dt.datetime | None  # latest order to be in time; None if needed now or already too late
    causes: tuple[str, ...]  # attacked assets that weaken the alternative

    @property
    def usable(self) -> bool:
        return self.verdict in (Verdict.ADEQUATE, Verdict.DELAYED, Verdict.PARTIAL)


@dataclass(frozen=True)
class Recommendation:
    function_id: str
    best: Option | None  # None: nothing in the catalogue helps
    others: tuple[Option, ...]  # the rest, best first
    fallback: bool  # restoration is expected in time, so the alternative is only a reserve


class Recommender:
    def __init__(self, g: nx.DiGraph, h_hour: dt.datetime):
        self.h_hour = h_hour
        self.catalogue: tuple[Alternative, ...] = tuple(g.graph.get("alternatives", ()))

    def recommend(self, state: FusionState, picture: MissionPicture) -> dict[str, Recommendation]:
        """Recommendation per function that is below its minimum and still needed."""
        return {r.function.id: self._for_function(r, state) for r in picture.functions
                if r.below and r.ttmi is not None}

    def _for_function(self, r: FunctionIndicators, state: FusionState) -> Recommendation:
        options = [self._assess(a, r, state) for a in self.catalogue if r.function.id in a.provides]
        order = {v: n for n, v in enumerate(Verdict)}
        options.sort(key=lambda o: (order[o.verdict], -o.capability, o.alternative.ready_min, o.alternative.id))
        best = options[0] if options and options[0].usable else None
        return Recommendation(
            function_id=r.function.id,
            best=best,
            others=tuple(o for o in options if o is not best),
            fallback=not r.function.continuous and r.ttmi > dt.timedelta(0) and r.restoration_at is not None and not r.late,
        )

    def _assess(self, a: Alternative, r: FunctionIndicators, state: FusionState) -> Option:
        intact, causes = 1.0, set()
        for node, weight in a.depends_on:
            loss = weight * state.degradation[node]
            intact *= 1.0 - loss
            if loss > EPS:
                causes |= state.causes[node]
        nominal, minimum = a.provides[r.function.id], r.function.min_capability
        capability = nominal * intact

        ready_at = state.at + dt.timedelta(minutes=a.ready_min)
        now_needed = r.function.continuous or r.ttmi <= dt.timedelta(0)
        needed_at = state.at + r.ttmi
        on_time = now_needed or ready_at <= needed_at
        # A window can still be used until it closes; a continuous function has no deadline.
        closes = None if r.decision_point is None else self.h_hour + dt.timedelta(minutes=r.decision_point.end_min)

        if capability >= minimum - EPS:
            verdict = Verdict.ADEQUATE if on_time else Verdict.DELAYED
        elif capability > r.capability + EPS:
            verdict = Verdict.PARTIAL
        else:
            verdict = Verdict.AFFECTED if nominal >= minimum - EPS else Verdict.INSUFFICIENT
        if verdict in (Verdict.ADEQUATE, Verdict.DELAYED, Verdict.PARTIAL) and closes is not None and ready_at > closes:
            verdict = Verdict.LATE
        return Option(
            alternative=a, capability=capability, verdict=verdict, ready_at=ready_at,
            start_by=needed_at - dt.timedelta(minutes=a.ready_min) if on_time and not now_needed else None,
            causes=tuple(sorted(causes)),
        )
