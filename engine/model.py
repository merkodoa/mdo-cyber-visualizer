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

    @property
    def key(self) -> tuple[str, EffectType]:
        return (self.asset, self.effect)


@dataclass(frozen=True)
class StatusChange:
    """Emitted by the fusion engine only when a node's status actually changes."""

    node_id: str
    old: Status
    new: Status
    degradation: float
    causes: tuple[str, ...]  # asset ids of the root-cause incidents
    at: dt.datetime
