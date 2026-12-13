"""Fusion engine core: degradation propagation, operational status, task criticality.

Implements thesis chapter 3: noisy-OR propagation (Eq. noisy-or, Alg. propagation),
three-level status with hysteresis (Eq. status) and the simplified TACS ranking
(Eq. tacs). Mission-function indicators are computed in engine/indicators.py.
"""

from __future__ import annotations

import datetime as dt
from dataclasses import dataclass
from typing import Iterable, Mapping

import networkx as nx

from engine.config import EngineConfig
from engine.effects import EFFECTS, direct_degradation
from engine.model import Incident, Layer, Status, StatusChange

EPS = 1e-9  # tolerance for comparisons with thresholds
STATUS_LAYERS = {Layer.UNIT.value, Layer.TASK.value, Layer.MISSION.value}
CIA = ("confidentiality", "integrity", "availability")


def _from_dependencies(g: nx.DiGraph, node: str, d: Mapping[str, float]) -> float:
    """Degradation that a node inherits from its dependencies (noisy-OR)."""
    p = 1.0
    for u, _, weight in g.in_edges(node, data="weight"):
        p *= 1.0 - weight * d[u]
    return 1.0 - p


def propagate(g: nx.DiGraph, direct: Mapping[str, float], previous: Mapping[str, float] | None = None,
              changed: Iterable[str] | None = None, order: list[str] | None = None) -> dict[str, float]:
    """Degradation score of every node.

    With ``previous`` and ``changed`` only the changed nodes and their descendants
    are recomputed. ``order`` is an optional cached topological order.
    """
    order = order if order is not None else list(nx.topological_sort(g))
    if previous is None or changed is None:
        d, affected = {}, None
    else:
        d, affected = dict(previous), set(changed)
        for n in list(affected):
            affected |= nx.descendants(g, n)
    for v in order:
        if affected is None or v in affected:
            d[v] = max(direct.get(v, 0.0), _from_dependencies(g, v, d))
    return d


def next_status(previous: Status, d: float, amber: float, red: float, hysteresis: float) -> Status:
    """Worsens as soon as a threshold is reached, improves only below threshold - hysteresis."""
    def active(threshold: float, was_active: bool) -> bool:
        return d >= (threshold - hysteresis if was_active else threshold) - EPS

    if active(red, previous.rank >= Status.RED.rank):
        return Status.RED
    if active(amber, previous.rank >= Status.AMBER.rank):
        return Status.AMBER
    return Status.GREEN


def root_causes(g: nx.DiGraph, direct: Mapping[str, float], d: Mapping[str, float],
                order: list[str] | None = None) -> dict[str, frozenset[str]]:
    """Attacked assets that determine the score of each node (one pass over the graph).

    A node passes on the causes of its dependencies only if what it inherits is not
    outweighed by its own direct degradation, and the other way round. An attack
    masked by a stronger one on the same path is therefore not reported as a cause.
    """
    causes: dict[str, frozenset[str]] = {}
    for v in order if order is not None else nx.topological_sort(g):
        found: set[str] = set()
        if d[v] > EPS:
            own, inherited = direct.get(v, 0.0), _from_dependencies(g, v, d)
            if own >= inherited - EPS:
                found.add(v)
            if inherited >= own - EPS:
                for u, _, weight in g.in_edges(v, data="weight"):
                    if weight * d[u] > EPS:
                        found |= causes[u]
        causes[v] = frozenset(found)
    return causes


@dataclass(frozen=True)
class TaskPriority:
    """Criticality (TACS) of the attacked asset that currently degrades the task most."""

    task: str
    asset: str
    score: float


@dataclass(frozen=True)
class FusionState:
    """Result of one engine update."""

    at: dt.datetime
    incidents: tuple[Incident, ...]
    direct: dict[str, float]
    degradation: dict[str, float]
    causes: dict[str, frozenset[str]]  # attacked assets behind each node's score
    statuses: dict[str, Status]  # units, tasks and missions
    changes: tuple[StatusChange, ...]  # only actual transitions, worst first
    priorities: tuple[TaskPriority, ...]  # affected tasks, most critical first


class FusionEngine:
    """Keeps the state between updates and reports only status transitions."""

    def __init__(self, g: nx.DiGraph, cfg: EngineConfig):
        self.g, self.cfg = g, cfg
        self._order = list(nx.topological_sort(g))
        self._direct: dict[str, float] = {}
        self._d = propagate(g, {}, order=self._order)
        self._causes = root_causes(g, {}, self._d, self._order)
        self._statuses = {n: Status.GREEN for n, a in g.nodes(data=True) if a["layer"] in STATUS_LAYERS}

    def update(self, incidents: Iterable[Incident], now: dt.datetime) -> FusionState:
        """Recompute the picture from the incidents that are active at ``now``."""
        active = tuple(i for i in incidents if i.first_seen <= now < i.expires_at)
        direct: dict[str, float] = {}
        for i in active:
            if i.asset not in self.g:
                raise ValueError(f"incident concerns unknown asset {i.asset!r}")
            d0 = direct_degradation(i.effect, i.severity, i.confidence)
            direct[i.asset] = max(d0, direct.get(i.asset, 0.0))

        changed = {n for n in direct.keys() | self._direct.keys()
                   if direct.get(n, 0.0) != self._direct.get(n, 0.0)}
        if changed:
            self._d = propagate(self.g, direct, self._d, changed, self._order)
            self._causes = root_causes(self.g, direct, self._d, self._order)
        self._direct = direct

        changes = []
        for n, old in self._statuses.items():
            new = next_status(old, self._d[n], self.cfg.threshold_amber, self.cfg.threshold_red, self.cfg.hysteresis)
            if new is not old:
                self._statuses[n] = new
                changes.append(StatusChange(n, old, new, self._d[n],
                                            tuple(sorted(self._causes[n])), now))
        changes.sort(key=lambda c: (-c.new.rank, -c.degradation, c.node_id))
        return FusionState(now, active, direct, dict(self._d), self._causes, dict(self._statuses),
                           tuple(changes),
                           self._priorities(active))

    def _priorities(self, active: tuple[Incident, ...]) -> tuple[TaskPriority, ...]:
        """TACS = TSAS * (w_atas * ATAS + w_tbs * TBS + w_vbs * VBS) for every affected task."""
        w = self.cfg.tacs_weights
        tasks = [n for n, a in self.g.nodes(data=True) if a["layer"] == Layer.TASK.value and self._causes[n]]
        best: dict[str, tuple[float, TaskPriority]] = {}
        for asset in sorted(set().union(*(self._causes[n] for n in tasks))):
            # What this attack alone does to the tasks; decides which asset is named.
            actual = propagate(self.g, {asset: self._direct[asset]}, order=self._order)
            # ATAS: degradation of the task if this asset alone failed completely. One
            # propagation pass is used instead of enumerating all dependency paths.
            atas = propagate(self.g, {asset: 1.0}, order=self._order)
            # TBS: simulated effect on confidentiality, integrity and availability.
            tbs = sum(max((i.severity for i in active if i.asset == asset and dim in EFFECTS[i.effect].affects),
                          default=0.0) for dim in CIA) / len(CIA)
            vbs = float(self.g.nodes[asset].get("cvss", 0.0)) / 10.0
            for n in tasks:
                if asset in self._causes[n] and (n not in best or actual[n] > best[n][0]):
                    score = self.g.nodes[n]["severity"] * (w["atas"] * atas[n] + w["tbs"] * tbs + w["vbs"] * vbs)
                    best[n] = actual[n], TaskPriority(n, asset, score)
        return tuple(sorted((p for _, p in best.values()), key=lambda p: (-p.score, p.task)))
