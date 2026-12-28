"""Domain model shared by all pipeline stages (thesis chapter 3).

Pipeline: AlertSource -> Ingestor -> FusionEngine -> Translator -> TAK server.
The objects below are the contracts passed between those stages.
"""

from __future__ import annotations

import datetime as dt
from dataclasses import dataclass, field
from enum import Enum


class Layer(str, Enum):
    """Layers of the cyber-physical dependency model (Table: layers)."""

    EQUIPMENT = "equipment"
    SERVICE = "service"
    INFORMATION = "information"
    TASK = "task"
    MISSION = "mission"
    UNIT = "unit"


class Status(str, Enum):
    """Operational status shown to the commander."""

    GREEN = "green"  # fully capable
    AMBER = "amber"  # degraded
    RED = "red"  # non-operational

    @property
    def rank(self) -> int:
        return {"green": 0, "amber": 1, "red": 2}[self.value]


class EffectType(str, Enum):
    """Cyber / EW effect taxonomy (Table: effects)."""

    DENIAL_OF_SERVICE = "DENIAL_OF_SERVICE"
    JAMMING = "JAMMING"
    ACM_MANIPULATION = "ACM_MANIPULATION"
    SPOOFING = "SPOOFING"
    MALWARE_WIPER = "MALWARE_WIPER"
    DATA_MANIPULATION = "DATA_MANIPULATION"
    COMMAND_INJECTION = "COMMAND_INJECTION"
    EXFILTRATION = "EXFILTRATION"


class AlertState(str, Enum):
    """Incident phase reported by an alert (Table: alert-schema)."""

    OPEN = "open"
    CONTAINED = "contained"
    RESOLVED = "resolved"


@dataclass(frozen=True)
class GeoArea:
    lat: float
    lon: float
    radius_m: float = 0.0


@dataclass(frozen=True)
class Alert:
    """A single raw alert as produced by a sensor / SIEM / the simulator."""

    alert_id: str
    timestamp: dt.datetime
    source: str
    target_asset: str
    effect: EffectType
    severity: float
    confidence: float
    ttl: int
    technique: str | None = None
    geo: GeoArea | None = None
    state: AlertState = AlertState.OPEN


@dataclass
class Incident:
    """Correlated alerts concerning one asset and one effect (output of ingestion)."""

    asset: str
    effect: EffectType
    severity: float
    confidence: float
    first_seen: dt.datetime
    last_seen: dt.datetime
    expires_at: dt.datetime
    alert_ids: list[str] = field(default_factory=list)
    technique: str | None = None
    geo: GeoArea | None = None
    state: AlertState = AlertState.OPEN

    @property
    def key(self) -> tuple[str, EffectType]:
        return (self.asset, self.effect)


@dataclass(frozen=True)
class DecisionPoint:
    """Moment or window at which a mission function is needed, in minutes after H-hour."""

    label: str
    start_min: float
    end_min: float


@dataclass(frozen=True)
class MissionFunction:
    """Commander-defined properties of a mission-function node (Table: mission-functions)."""

    id: str  # short id shown on the label, e.g. MF1
    name: str  # short name shown on the label, e.g. C2 LINK
    node_id: str  # dependency-graph node that realises the function
    min_capability: float  # c_min in (0, 1]
    domain: str  # responsible domain (FR17)
    decision_points: tuple[DecisionPoint, ...] = ()
    continuous: bool = False  # needed all the time, so the impact is immediate


@dataclass(frozen=True)
class Alternative:
    """Means that can replace mission functions, listed during planning (see engine/recommend.py)."""

    id: str
    label: str
    provides: dict[str, float]  # mission function id -> share of the function in (0, 1] when intact
    ready_min: float  # preparation time from the order, in minutes
    depends_on: tuple[tuple[str, float], ...] = ()  # (graph node, weight), as in the dependency graph


@dataclass(frozen=True)
class StatusChange:
    """Emitted by the fusion engine only when a node's status actually changes."""

    node_id: str
    old: Status
    new: Status
    degradation: float
    causes: tuple[str, ...]  # asset ids of the root-cause incidents
    at: dt.datetime
