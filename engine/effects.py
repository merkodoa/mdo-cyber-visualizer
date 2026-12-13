"""Effect taxonomy: how each cyber / EW effect translates into direct degradation.

Based on Segovia-Ferreira et al. (cyber-physical attack classes) extended with
EW and space-segment effects (thesis chapter 3, Table: effects).
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Callable

from engine.model import EffectType

HOUR = 3600.0


@dataclass(frozen=True)
class EffectProfile:
    label: str  # short human-readable name used in CoT remarks
    affects: tuple[str, ...]  # subset of {"availability", "integrity", "confidentiality", "safety"}
    direct: Callable[[float, float], float]  # (severity, confidence) -> direct degradation d0
    restoration_s: float | None  # default restoration time r(e), synthetic; None = no estimate


def _severity(s: float, c: float) -> float:
    return s


def _severity_x_confidence(s: float, c: float) -> float:
    return s * c


EFFECTS: dict[EffectType, EffectProfile] = {
    EffectType.DENIAL_OF_SERVICE: EffectProfile("Denial of service", ("availability",), _severity, 1 * HOUR),
    EffectType.JAMMING: EffectProfile("RF jamming", ("availability",), _severity, 0.5 * HOUR),
    EffectType.ACM_MANIPULATION: EffectProfile("ACM feedback manipulation", ("availability",), _severity, 2 * HOUR),
    EffectType.SPOOFING: EffectProfile("Spoofing", ("integrity",), _severity_x_confidence, 1 * HOUR),
    EffectType.MALWARE_WIPER: EffectProfile("Wiper malware", ("availability",), lambda s, c: 1.0, 24 * HOUR),
    EffectType.DATA_MANIPULATION: EffectProfile("Data manipulation", ("integrity",), _severity_x_confidence, 4 * HOUR),
    EffectType.COMMAND_INJECTION: EffectProfile("Command injection", ("integrity", "safety"), _severity, 4 * HOUR),
    EffectType.EXFILTRATION: EffectProfile("Data exfiltration", ("confidentiality",), lambda s, c: 0.2 * s, None),
}


def direct_degradation(effect: EffectType, severity: float, confidence: float) -> float:
    """Direct degradation d0 of the attacked node, clamped to [0, 1]."""
    value = EFFECTS[effect].direct(severity, confidence)
    return min(1.0, max(0.0, value))
