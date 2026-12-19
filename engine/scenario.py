"""Scenario timeline loading (topology + timed alerts + expected statuses)."""

from __future__ import annotations

import datetime as dt
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import networkx as nx
import yaml

from engine.alerts import parse_alert
from engine.model import Alert, Layer, Status
from engine.topology import load_topology


class ScenarioError(ValueError):
    pass


@dataclass(frozen=True)
class TimedAlert:
    t: float  # seconds from scenario start
    alert: Alert


@dataclass(frozen=True)
class Checkpoint:
    t: float
    statuses: dict[str, Status]


@dataclass
class Scenario:
    name: str
    topology: nx.DiGraph
    start: dt.datetime
    h_hour: dt.datetime  # reference time of the decision points
    alerts: list[TimedAlert] = field(default_factory=list)
    expected: list[Checkpoint] = field(default_factory=list)

    @property
    def duration(self) -> float:
        times = [a.t for a in self.alerts] + [c.t for c in self.expected]
        return max(times, default=0.0)


def load_scenario(path: str | Path, start: dt.datetime | None = None,
                  h_hour: dt.datetime | None = None) -> Scenario:
    """Load a timeline file; alert timestamps are start + t.

    The start is given directly, or follows from ``h_hour`` and the scenario's
    ``starts_at_h_plus_min``; by default it is now (UTC).

    An alert with ``every`` (and optionally ``until``, default: its own t) stands for a
    sensor that repeats the report every ``every`` seconds from t to ``until``.
    """
    path = Path(path)
    data: dict[str, Any] = yaml.safe_load(path.read_text(encoding="utf-8"))
    name = data.get("scenario", path.stem)
    if "topology" not in data:
        raise ScenarioError(f"{path.name}: missing 'topology'")
    topology = load_topology(path.parent / data["topology"])
    offset = dt.timedelta(minutes=float(data.get("starts_at_h_plus_min", 0)))
    if start is None and h_hour is not None:
        start = h_hour + offset
    start = (start or dt.datetime.now(dt.timezone.utc)).astimezone(dt.timezone.utc)
    h_hour = start - offset
    scenario = Scenario(name=name, topology=topology, start=start, h_hour=h_hour)

    # Alerts may be grouped by attack in the file; they are replayed sorted by t
    # (stable sort keeps file order for equal t).
    for i, raw in enumerate(data.get("alerts", [])):
        raw = dict(raw)
        t = float(raw.pop("t", -1))
        if t < 0:
            raise ScenarioError(f"alert #{i}: 't' must be >= 0")
        every, until = raw.pop("every", None), float(raw.pop("until", t))
        if every is None:
            times = [t]
        elif float(every) <= 0 or until < t:
            raise ScenarioError(f"alert #{i}: 'every' must be > 0 and 'until' >= t")
        else:
            times = [t + k * float(every) for k in range(int((until - t) / float(every) + 1e-9) + 1)]
        for k, at in enumerate(times):
            one = dict(raw)
            one.setdefault("alert_id", f"{name}-{i:04d}" if every is None else f"{name}-{i:04d}-{k:03d}")
            one.setdefault("timestamp", _iso_utc(start + dt.timedelta(seconds=at)))
            alert = parse_alert(one)
            if alert.target_asset not in topology:
                raise ScenarioError(f"alert {alert.alert_id}: unknown target_asset {alert.target_asset!r}")
            scenario.alerts.append(TimedAlert(at, alert))
    scenario.alerts.sort(key=lambda a: a.t)

    for i, raw in enumerate(data.get("expected", [])):
        statuses: dict[str, Status] = {}
        for node_id, value in (raw.get("statuses") or {}).items():
            if node_id not in topology or topology.nodes[node_id]["layer"] != Layer.UNIT.value:
                raise ScenarioError(f"expected #{i}: {node_id!r} is not a unit in the topology")
            try:
                statuses[node_id] = Status(str(value).lower())
            except ValueError as exc:
                raise ScenarioError(f"expected #{i}: invalid status {value!r}") from exc
        scenario.expected.append(Checkpoint(float(raw["t"]), statuses))
    return scenario


def _iso_utc(t: dt.datetime) -> str:
    return t.astimezone(dt.timezone.utc).isoformat().replace("+00:00", "Z")
