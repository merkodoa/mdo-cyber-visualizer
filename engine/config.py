"""Typed access to config/engine.yaml with validation."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any

import yaml

from engine.iconset import ICONS, suspected
from engine.model import EffectType, Status

DEFAULT_PATH = Path(__file__).resolve().parent.parent / "config" / "engine.yaml"


class ConfigError(ValueError):
    pass


def rgb_to_cot_argb(hex_rgb: str, alpha: float = 1.0) -> int:
    """'#FFA500' -> signed 32-bit ARGB int as used by CoT <color>/<strokeColor>."""
    h = hex_rgb.lstrip("#")
    if len(h) != 6:
        raise ConfigError(f"colour {hex_rgb!r} must be #RRGGBB")
    value = (round(alpha * 255) << 24) | int(h, 16)
    return value - (1 << 32) if value >= (1 << 31) else value


@dataclass(frozen=True)
class EngineConfig:
    threshold_amber: float
    threshold_red: float
    hysteresis: float
    tacs_weights: dict[str, float]
    correlation_window_s: float
    min_confidence: float
    heartbeat_s: float
    stale_factor: float
    priority_notify_top: int
    domain_callsigns: dict[str, tuple[str, ...]]
    status_colours: dict[Status, str]
    symbology: dict[str, Any]
    effect_icons: dict[EffectType, str]

    @property
    def stale_s(self) -> float:
        return self.heartbeat_s * self.stale_factor

    def status_argb(self, status: Status, alpha: float = 1.0) -> int:
        return rgb_to_cot_argb(self.status_colours[status], alpha)


def load_config(path: str | Path = DEFAULT_PATH) -> EngineConfig:
    data = yaml.safe_load(Path(path).read_text(encoding="utf-8"))
    p, ing, dis, sym = data["propagation"], data["ingestion"], data["dissemination"], data["symbology"]

    amber, red, hyst = float(p["threshold_amber"]), float(p["threshold_red"]), float(p["hysteresis"])
    if not 0.0 < amber < red <= 1.0:
        raise ConfigError("thresholds must satisfy 0 < amber < red <= 1")
    if not 0.0 <= hyst < amber:
        raise ConfigError("hysteresis must be in [0, threshold_amber)")
    weights = {k: float(v) for k, v in p["tacs_weights"].items()}
    if set(weights) != {"atas", "tbs", "vbs"} or abs(sum(weights.values()) - 1.0) > 1e-9:
        raise ConfigError("tacs_weights must define atas, tbs, vbs summing to 1")

    colours = {Status(k): v for k, v in sym["status_colours"].items()}
    if set(colours) != set(Status):
        raise ConfigError("status_colours must define green, amber and red")
    for c in colours.values():
        rgb_to_cot_argb(c)  # validates format

    icons = {EffectType(k): v for k, v in sym["effect_icons"].items()}
    missing = set(EffectType) - set(icons)
    if missing:
        raise ConfigError(f"effect_icons missing for: {sorted(e.value for e in missing)}")

    unknown = {n for f in icons.values() for n in (f, suspected(f))} - set(ICONS)
    if unknown:
        raise ConfigError(f"effect_icons not in the iconset: {sorted(unknown)}")
    if not 0.0 <= float(sym["confirmed_confidence"]) <= 1.0:
        raise ConfigError("confirmed_confidence must be in [0, 1]")

    cfg = EngineConfig(
        threshold_amber=amber,
        threshold_red=red,
        hysteresis=hyst,
        tacs_weights=weights,
        correlation_window_s=float(ing["correlation_window_s"]),
        min_confidence=float(ing["min_confidence"]),
        heartbeat_s=float(dis["heartbeat_s"]),
        stale_factor=float(dis["stale_factor"]),
        priority_notify_top=int(dis["priority_notify_top"]),
        domain_callsigns={k: tuple(v) for k, v in (dis.get("domain_callsigns") or {}).items()},
        status_colours=colours,
        symbology=sym,
        effect_icons=icons,
    )
    if cfg.heartbeat_s <= 0 or cfg.stale_factor < 1:
        raise ConfigError("heartbeat_s must be > 0 and stale_factor >= 1")
    return cfg
