import copy
import datetime as dt
from pathlib import Path

import pytest
import yaml

from engine.alerts import AlertValidationError, alert_to_dict, parse_alert
from engine.config import ConfigError, load_config, rgb_to_cot_argb
from engine.effects import EFFECTS, direct_degradation
from engine.model import EffectType, Status
from engine.scenario import ScenarioError, load_scenario
from engine.topology import TopologyError, build_topology, impacted_units
from engine.validate import main as validate_main

ROOT = Path(__file__).resolve().parent.parent
TOPOLOGY = ROOT / "scenarios" / "demo_topology.yaml"
TIMELINE = ROOT / "scenarios" / "demo_timeline.yaml"
CONFIG = ROOT / "config" / "engine.yaml"

VALID_ALERT = {
    "alert_id": "a1",
    "timestamp": "2026-12-03T10:00:00Z",
    "source": "sim",
    "target_asset": "SAT-KA-01",
    "effect": "ACM_MANIPULATION",
    "severity": 0.8,
    "confidence": 0.9,
    "ttl": 120,
    "geo": {"lat": 52.2, "lon": 21.0, "radius_m": 1000},
}


# --- alerts -----------------------------------------------------------------

def test_valid_alert_roundtrip():
    alert = parse_alert(VALID_ALERT)
    assert alert.effect is EffectType.ACM_MANIPULATION
    assert alert.timestamp == dt.datetime(2026, 12, 3, 10, tzinfo=dt.timezone.utc)
    assert parse_alert(alert_to_dict(alert)) == alert


@pytest.mark.parametrize("field,value", [
    ("effect", "LASER"),
    ("severity", 1.5),
    ("confidence", -0.1),
    ("ttl", 0),
    ("timestamp", "yesterday"),
    ("unexpected", "x"),
])
def test_invalid_alert_rejected(field, value):
    bad = dict(VALID_ALERT, **{field: value})
    with pytest.raises(AlertValidationError):
        parse_alert(bad)


def test_alert_requires_timezone():
    with pytest.raises(AlertValidationError):
        parse_alert(dict(VALID_ALERT, timestamp="2026-12-03T10:00:00"))


# --- effects ----------------------------------------------------------------

def test_every_effect_has_profile():
    assert set(EFFECTS) == set(EffectType)


def test_direct_degradation_rules():
    assert direct_degradation(EffectType.JAMMING, 0.8, 0.5) == pytest.approx(0.8)
    assert direct_degradation(EffectType.SPOOFING, 0.8, 0.5) == pytest.approx(0.4)
    assert direct_degradation(EffectType.MALWARE_WIPER, 0.1, 0.1) == 1.0
    assert direct_degradation(EffectType.EXFILTRATION, 0.5, 1.0) == pytest.approx(0.1)


# --- topology ---------------------------------------------------------------

@pytest.fixture
def topo_data():
    return yaml.safe_load(TOPOLOGY.read_text(encoding="utf-8"))


def test_demo_topology_extended(topo_data):
    g = build_topology(topo_data)
    assert g.number_of_nodes() == 17  # incl. LOG-DB-01 (phase 5)
    assert impacted_units(g, "GNSS-RX-1COY") == ["UNIT-1COY"]


def _mutate(data, fn):
    d = copy.deepcopy(data)
    fn(d)
    return d


@pytest.mark.parametrize("mutation", [
    lambda d: d["nodes"].append(dict(d["nodes"][0])),                        # duplicate id
    lambda d: d["nodes"][-1].pop("geo"),                                       # unit without geo
    lambda d: d["nodes"][-1].pop("cot_type"),                                  # unit without cot_type
    lambda d: d["nodes"].append({"id": "X", "layer": "task", "label": "x", "severity": 2}),
    lambda d: d["nodes"].append({"id": "X", "layer": "service", "label": "x", "geo": {"lat": 1, "lon": 1}}),
    lambda d: d["nodes"].append({"id": "X", "layer": "service", "label": "x", "cvss": 5}),
    lambda d: d["edges"].append({"from": "SAT-KA-01", "depends_on": "UNIT-1COY"}),   # cycle
    lambda d: d["edges"].append(dict(d["edges"][0])),                          # duplicate edge
    lambda d: d["edges"].append({"from": "SAT-KA-01", "depends_on": "NOPE"}),
])
def test_invalid_topology_rejected(topo_data, mutation):
    with pytest.raises(TopologyError):
        build_topology(_mutate(topo_data, mutation))


# --- scenario ---------------------------------------------------------------

def test_demo_scenario_loads():
    start = dt.datetime(2026, 12, 3, 12, tzinfo=dt.timezone.utc)
    sc = load_scenario(TIMELINE, start=start)
    assert len(sc.alerts) == 24
    assert [a.t for a in sc.alerts] == sorted(a.t for a in sc.alerts)
    assert sc.alerts[0].alert.timestamp == start + dt.timedelta(seconds=10)
    assert len({a.alert.alert_id for a in sc.alerts}) == len(sc.alerts)
    assert sc.expected[2].statuses["UNIT-1COY"] is Status.RED


def test_scenario_rejects_unknown_asset(tmp_path):
    (tmp_path / "topo.yaml").write_text(TOPOLOGY.read_text(encoding="utf-8"), encoding="utf-8")
    (tmp_path / "tl.yaml").write_text(
        "topology: topo.yaml\nalerts:\n"
        "  - {t: 1, source: s, target_asset: NOPE, effect: JAMMING, severity: 1, confidence: 1, ttl: 5}\n",
        encoding="utf-8")
    with pytest.raises(ScenarioError):
        load_scenario(tmp_path / "tl.yaml")


def test_scenario_rejects_non_unit_checkpoint(tmp_path):
    (tmp_path / "topo.yaml").write_text(TOPOLOGY.read_text(encoding="utf-8"), encoding="utf-8")
    (tmp_path / "tl.yaml").write_text(
        "topology: topo.yaml\nexpected:\n  - {t: 1, statuses: {SAT-KA-01: red}}\n", encoding="utf-8")
    with pytest.raises(ScenarioError):
        load_scenario(tmp_path / "tl.yaml")


# --- config -----------------------------------------------------------------

def test_config_loads_and_colours():
    cfg = load_config(CONFIG)
    assert cfg.threshold_amber < cfg.threshold_red
    assert cfg.status_argb(Status.RED) == -65536          # 0xFFFF0000
    assert cfg.status_argb(Status.AMBER) == -23296        # 0xFFFFA500
    assert rgb_to_cot_argb("#000000", alpha=0.0) == 0
    assert set(cfg.effect_icons) == set(EffectType)


def test_config_rejects_bad_thresholds(tmp_path):
    data = yaml.safe_load(CONFIG.read_text(encoding="utf-8"))
    data["propagation"]["threshold_amber"] = 0.8
    p = tmp_path / "engine.yaml"
    p.write_text(yaml.safe_dump(data), encoding="utf-8")
    with pytest.raises(ConfigError):
        load_config(p)


# --- CLI --------------------------------------------------------------------

def test_validate_cli_ok(capsys):
    assert validate_main([str(TIMELINE)]) == 0
    assert "[+] OK" in capsys.readouterr().out
