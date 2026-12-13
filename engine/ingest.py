"""Ingestion: validate raw alerts and correlate them into incidents (FR3, FR4)."""

from __future__ import annotations

import datetime as dt
from dataclasses import dataclass
from enum import Enum
from typing import Any

import networkx as nx

from engine.alerts import AlertValidationError, parse_alert
from engine.config import EngineConfig
from engine.model import Alert, AlertState, EffectType, Incident


class Outcome(str, Enum):
    """What happened to an alert (written to the event log)."""

    OPENED = "opened"
    MERGED = "merged"
    CONTAINED = "contained"
    RESOLVED = "resolved"
    DUPLICATE = "duplicate"
    LOW_CONFIDENCE = "low_confidence"
    NO_INCIDENT = "no_incident"  # containment or resolution of an incident that is not open
    INVALID = "invalid"


@dataclass(frozen=True)
class IngestResult:
    outcome: Outcome
    alert: Alert | None = None
    incident: Incident | None = None
    error: str | None = None

    @property
    def changes_picture(self) -> bool:
        return self.incident is not None


class Ingestor:
    """Keeps at most one incident per (asset, effect).

    An alert joins the incident if it is still active or if the last alert is no
    older than the correlation window. The severity is the maximum of the merged
    alerts and every alert extends the lifetime.
    """

    def __init__(self, g: nx.DiGraph, cfg: EngineConfig):
        self.g = g
        self.window = dt.timedelta(seconds=cfg.correlation_window_s)
        self.min_confidence = cfg.min_confidence
        self._incidents: dict[tuple[str, EffectType], Incident] = {}
        self._seen: set[str] = set()

    def submit(self, raw: dict[str, Any]) -> IngestResult:
        """Validate and correlate a raw alert; a bad alert never stops the pipeline."""
        try:
            return self.accept(parse_alert(raw))
        except AlertValidationError as exc:
            return IngestResult(Outcome.INVALID, error=str(exc))

    def accept(self, a: Alert) -> IngestResult:
        if a.target_asset not in self.g:
            return IngestResult(Outcome.INVALID, a, error=f"unknown target_asset {a.target_asset!r}")
        if a.alert_id in self._seen:
            return IngestResult(Outcome.DUPLICATE, a)
        self._seen.add(a.alert_id)
        if a.confidence < self.min_confidence:
            return IngestResult(Outcome.LOW_CONFIDENCE, a)

        expires = a.timestamp + dt.timedelta(seconds=a.ttl)
        i = self._incidents.get((a.target_asset, a.effect))
        if i is not None and (i.state is AlertState.RESOLVED
                              or a.timestamp > max(i.expires_at, i.last_seen + self.window)):
            i = None  # closed; a new alert opens a new incident
        if a.state is not AlertState.OPEN:
            if i is None:
                return IngestResult(Outcome.NO_INCIDENT, a)
            i.state = a.state
            i.last_seen = max(i.last_seen, a.timestamp)
            i.alert_ids.append(a.alert_id)
            if a.state is AlertState.RESOLVED:
                i.expires_at = a.timestamp
                return IngestResult(Outcome.RESOLVED, a, i)
            i.expires_at = max(i.expires_at, expires)
            return IngestResult(Outcome.CONTAINED, a, i)

        if i is None:
            i = Incident(a.target_asset, a.effect, a.severity, a.confidence, a.timestamp, a.timestamp,
                         expires, [a.alert_id], a.technique, a.geo)
            self._incidents[i.key] = i
            return IngestResult(Outcome.OPENED, a, i)
        i.severity, i.confidence = max(i.severity, a.severity), max(i.confidence, a.confidence)
        i.first_seen = min(i.first_seen, a.timestamp)  # alerts may arrive out of order
        i.last_seen, i.expires_at = max(i.last_seen, a.timestamp), max(i.expires_at, expires)
        i.technique, i.geo = a.technique or i.technique, a.geo or i.geo
        i.state = AlertState.OPEN  # the attack continues after containment
        i.alert_ids.append(a.alert_id)
        return IngestResult(Outcome.MERGED, a, i)

    def active(self, now: dt.datetime) -> list[Incident]:
        return [i for i in self._incidents.values() if i.first_seen <= now < i.expires_at]
