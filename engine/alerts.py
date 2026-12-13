"""Alert parsing and validation against engine/schemas/alert.schema.json."""

from __future__ import annotations

import datetime as dt
import json
from functools import lru_cache
from pathlib import Path
from typing import Any

import jsonschema

from engine.model import Alert, AlertState, EffectType, GeoArea

SCHEMA_PATH = Path(__file__).resolve().parent / "schemas" / "alert.schema.json"


class AlertValidationError(ValueError):
    pass


@lru_cache(maxsize=1)
def _validator() -> jsonschema.Draft202012Validator:
    schema = json.loads(SCHEMA_PATH.read_text(encoding="utf-8"))
    return jsonschema.Draft202012Validator(schema, format_checker=jsonschema.FormatChecker())


def _parse_time(value: str) -> dt.datetime:
    # jsonschema checks "date-time" only with optional extras installed, so check here.
    try:
        t = dt.datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError as exc:
        raise AlertValidationError(f"timestamp {value!r} is not ISO 8601") from exc
    if t.tzinfo is None:
        raise AlertValidationError(f"timestamp {value!r} has no timezone")
    return t.astimezone(dt.timezone.utc)


def parse_alert(data: dict[str, Any]) -> Alert:
    """Validate a raw alert dict and convert it to an Alert."""
    errors = sorted(_validator().iter_errors(data), key=lambda e: list(e.path))
    if errors:
        msgs = "; ".join(f"{'/'.join(map(str, e.path)) or '<root>'}: {e.message}" for e in errors)
        raise AlertValidationError(f"invalid alert {data.get('alert_id', '?')}: {msgs}")
    geo = data.get("geo")
    return Alert(
        alert_id=data["alert_id"],
        timestamp=_parse_time(data["timestamp"]),
        source=data["source"],
        target_asset=data["target_asset"],
        effect=EffectType(data["effect"]),
        severity=float(data["severity"]),
        confidence=float(data["confidence"]),
        ttl=int(data["ttl"]),
        technique=data.get("technique"),
        geo=GeoArea(geo["lat"], geo["lon"], float(geo.get("radius_m", 0.0))) if geo else None,
        state=AlertState(data.get("state", "open")),
    )


def alert_to_dict(alert: Alert) -> dict[str, Any]:
    """Inverse of parse_alert (used by the simulator and for logging)."""
    out: dict[str, Any] = {
        "alert_id": alert.alert_id,
        "timestamp": alert.timestamp.astimezone(dt.timezone.utc).isoformat().replace("+00:00", "Z"),
        "source": alert.source,
        "target_asset": alert.target_asset,
        "effect": alert.effect.value,
        "severity": alert.severity,
        "confidence": alert.confidence,
        "ttl": alert.ttl,
    }
    if alert.state is not AlertState.OPEN:
        out["state"] = alert.state.value
    if alert.technique:
        out["technique"] = alert.technique
    if alert.geo:
        out["geo"] = {"lat": alert.geo.lat, "lon": alert.geo.lon, "radius_m": alert.geo.radius_m}
    return out
