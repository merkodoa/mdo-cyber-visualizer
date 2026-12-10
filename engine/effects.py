"""Effect taxonomy: how each cyber / EW effect translates into direct degradation.

Based on Segovia-Ferreira et al. (cyber-physical attack classes) extended with
EW and space-segment effects (thesis chapter 3, Table: effects).
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Callable

from engine.model import EffectType


@dataclass(frozen=True)
class EffectProfile:
    label: str  # short human-readable name used in CoT remarks
    affects: tuple[str, ...]  # subset of {"availability", "integrity", "confidentiality", "safety"}
    direct: Callable[[float, float], float]  # (severity, confidence) -> direct degradation d0


def _severity(s: float, c: float) -> float:
    return s


def _severity_x_confidence(s: float, c: float) -> float:
    return s * c


EFFECTS: dict[EffectType, EffectProfile] = {
    EffectType.DENIAL_OF_SERVICE: EffectProfile("Denial of service", ("availability",), _severity),
    EffectType.JAMMING: EffectProfile("RF jamming", ("availability",), _severity),
    EffectType.ACM_MANIPULATION: EffectProfile("ACM feedback manipulation", ("availability",), _severity),
    EffectType.SPOOFING: EffectProfile("Spoofing", ("integrity",), _severity_x_confidence),
    EffectType.MALWARE_WIPER: EffectProfile("Wiper malware", ("availability",), lambda s, c: 1.0),
    EffectType.DATA_MANIPULATION: EffectProfile("Data manipulation", ("integrity",), _severity_x_confidence),
    EffectType.COMMAND_INJECTION: EffectProfile("Command injection", ("integrity", "safety"), _severity),
    EffectType.EXFILTRATION: EffectProfile("Data exfiltration", ("confidentiality",), lambda s, c: 0.2 * s),
}


def direct_degradation(effect: EffectType, severity: float, confidence: float) -> float:
    """Direct degradation d0 of the attacked node, clamped to [0, 1]."""
    value = EFFECTS[effect].direct(severity, confidence)
    return min(1.0, max(0.0, value))
