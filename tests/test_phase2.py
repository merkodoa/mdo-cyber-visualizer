"""Propagation, status hysteresis, task criticality and mission-function indicators."""

import copy
import datetime as dt
import time
from pathlib import Path

import networkx as nx
import pytest
import yaml

from engine.assess import START, main as assess_main, merge_alerts, replay
from engine.config import load_config
from engine.effects import EFFECTS
from engine.indicators import IndicatorEngine, next_decision_point
from engine.model import EffectType, Incident, Status
from engine.propagation import FusionEngine, next_status, propagate, root_causes
from engine.scenario import load_scenario
from engine.topology import TopologyError, build_topology, load_topology, mission_functions

ROOT = Path(__file__).resolve().parent.parent
TOPOLOGY = ROOT / "scenarios" / "demo_topology.yaml"
TIMELINE = ROOT / "scenarios" / "demo_timeline.yaml"
CFG = load_config()
H_HOUR = dt.datetime(2026, 12, 1, 12, 0, tzinfo=dt.timezone.utc)
MIN = dt.timedelta(minutes=1)


def graph(*edges):
    g = nx.DiGraph()
    for u, v, w in edges:
        g.add_edge(u, v, weight=w)
    return g


def incident(asset, effect, severity, at=START, ttl_min=600, confidence=0.9):
    return Incident(asset, effect, severity, confidence, at, at, at + ttl_min * MIN)


@pytest.fixture
def demo():
    g = load_topology(TOPOLOGY)
    return FusionEngine(g, CFG), IndicatorEngine(g, H_HOUR, CFG.hysteresis)


# --- propagation ------------------------------------------------------------

def test_full_dependency_passes_full_degradation():
    assert propagate(graph(("a", "b", 1.0)), {"a": 1.0})["b"] == 1.0


def test_noisy_or_combines_dependencies():
    d = propagate(graph(("a", "c", 0.5), ("b", "c", 0.8)), {"a": 0.6, "b": 0.5})
    assert d["c"] == pytest.approx(1 - 0.7 * 0.6)


def test_direct_degradation_wins_when_larger():
    g = graph(("a", "b", 0.5))
    assert propagate(g, {"a": 0.4, "b": 0.9})["b"] == 0.9
    assert propagate(g, {"a": 0.4, "b": 0.1})["b"] == pytest.approx(0.2)


def test_incremental_equals_full_recomputation():
    g = nx.DiGraph((u, v, {"weight": ((u * 7 + v) % 10) / 10}) for u, v in nx.gnp_random_graph(
        60, 0.1, seed=1, directed=True).edges if u < v)
    before = {0: 0.5, 5: 0.9}
    after = {0: 0.5, 5: 0.2, 11: 0.7}
    before, after = ({k: v for k, v in x.items() if k in g} for x in (before, after))
    changed = {n for n in before.keys() | after.keys() if before.get(n) != after.get(n)}
    partial = propagate(g, after, propagate(g, before), changed)
    assert partial == pytest.approx(propagate(g, after))


def test_masked_attack_is_not_a_root_cause():
    g = graph(("sat", "gs", 1.0), ("gs", "svc", 1.0))
    direct = {"sat": 0.6, "gs": 0.06}
    assert root_causes(g, direct, propagate(g, direct))["svc"] == {"sat"}


def test_5000_nodes_within_a_second():  # NFR2, including causes, statuses and ranking
    layers = ["equipment"] * 5 + ["service"] * 2 + ["information", "task", "unit"]
    g = nx.DiGraph()
    for v in range(5000):
        g.add_node(v, layer=layers[v * 10 // 5000], severity=0.5)
        g.add_edges_from(((u, v) for u in {v // 2, v // 3} if u != v), weight=0.9)
    fusion = FusionEngine(g, CFG)
    start = time.perf_counter()
    state = fusion.update([incident(1, EffectType.JAMMING, 1.0)], START)
    assert time.perf_counter() - start < 1.0
    assert state.changes


# --- status -----------------------------------------------------------------

@pytest.mark.parametrize("previous,d,expected", [
    (Status.GREEN, 0.299, Status.GREEN),
    (Status.GREEN, 0.3, Status.AMBER),
    (Status.GREEN, 0.7, Status.RED),
    (Status.AMBER, 0.27, Status.AMBER),  # inside the margin: no flicker
    (Status.AMBER, 0.24, Status.GREEN),
    (Status.AMBER, 0.68, Status.AMBER),
    (Status.RED, 0.66, Status.RED),
    (Status.RED, 0.64, Status.AMBER),
    (Status.RED, 0.27, Status.AMBER),
    (Status.RED, 0.0, Status.GREEN),
])
def test_status_hysteresis(previous, d, expected):
    assert next_status(previous, d, 0.3, 0.7, 0.05) is expected


def test_only_transitions_are_reported(demo):
    fusion, _ = demo
    attack = [incident("SAT-KA-01", EffectType.ACM_MANIPULATION, 0.6)]
    first = fusion.update(attack, START)
    unit = next(c for c in first.changes if c.node_id == "UNIT-1COY")
    assert (unit.old, unit.new, unit.causes) == (Status.GREEN, Status.RED, ("SAT-KA-01",))
    assert fusion.update(attack, START + MIN).changes == ()
    back = fusion.update([], START + 2 * MIN)
    assert {c.new for c in back.changes} == {Status.GREEN}


def test_expired_and_unknown_incidents(demo):
    fusion, _ = demo
    old = incident("SAT-KA-01", EffectType.ACM_MANIPULATION, 0.6, ttl_min=1)
    assert fusion.update([old], START + MIN).incidents == ()
    with pytest.raises(ValueError):
        fusion.update([incident("NOPE", EffectType.JAMMING, 0.5)], START)


def test_tacs_ranks_tasks_and_ignores_noise(demo):
    fusion, _ = demo
    state = fusion.update([
        incident("GNSS-RX-1COY", EffectType.JAMMING, 0.8),
        incident("RAIL-SCADA-01", EffectType.DENIAL_OF_SERVICE, 0.8),
        incident("SAT-KA-01", EffectType.ACM_MANIPULATION, 0.6),
        incident("SATCOM-GS-01", EffectType.EXFILTRATION, 0.3),
    ], START)
    assert [p.task for p in state.priorities] == ["TASK-DEFEND-SECTOR", "TASK-RESUPPLY"]
    assert state.priorities[0].asset == "SAT-KA-01"
    # TSAS * (0.6 * ATAS + 0.2 * TBS + 0.2 * VBS)
    assert state.priorities[1].score == pytest.approx(0.7 * (0.6 * 0.567 + 0.2 * 0.8 / 3 + 0.2 * 0.98))


def test_priority_names_the_attack_that_hurts_most(demo):
    fusion, _ = demo
    state = fusion.update([
        incident("GNSS-RX-1COY", EffectType.JAMMING, 0.8),
        incident("SATCOM-GS-01", EffectType.EXFILTRATION, 0.3),  # noise on a more critical asset
    ], START)
    assert [(p.task, p.asset) for p in state.priorities] == [("TASK-DEFEND-SECTOR", "GNSS-RX-1COY")]


# --- mission functions in the topology --------------------------------------

def test_demo_mission_functions():
    fs = {f.id: f for f in mission_functions(load_topology(TOPOLOGY))}
    assert {k: f.min_capability for k, f in fs.items()} == {"MF1": 0.6, "MF2": 0.7, "MF3": 0.8, "MF4": 0.5}
    assert fs["MF4"].continuous and not fs["MF1"].continuous


@pytest.mark.parametrize("change", [
    {"min_capability": 0},
    {"min_capability": 1.2},
    {"id": "MF2"},                                             # duplicate
    {"domain": None},
    {"continuous": True},                                      # both kinds of need
    {"decision_points": []},                                   # neither
    {"decision_points": [{"label": "x", "start_min": 10, "end_min": 5}]},
    {"typo": 1},
])
def test_invalid_mission_function_rejected(change):
    data = yaml.safe_load(TOPOLOGY.read_text(encoding="utf-8"))
    node = next(n for n in data["nodes"] if n["id"] == "SVC-C2-LINK")
    node["mission_function"].update(change)
    with pytest.raises(TopologyError):
        build_topology(data)


def test_mission_function_only_on_function_layers():
    data = yaml.safe_load(TOPOLOGY.read_text(encoding="utf-8"))
    mf = copy.deepcopy(next(n for n in data["nodes"] if n["id"] == "SVC-PNT")["mission_function"])
    data["nodes"][0]["mission_function"] = dict(mf, id="MF9")
    with pytest.raises(TopologyError):
        build_topology(data)


# --- indicators -------------------------------------------------------------

def test_restoration_times_match_thesis_table():
    hours = {e.value: p.restoration_s and p.restoration_s / 3600 for e, p in EFFECTS.items()}
    assert hours == {"DENIAL_OF_SERVICE": 1, "JAMMING": 0.5, "ACM_MANIPULATION": 2, "SPOOFING": 1,
                     "MALWARE_WIPER": 24, "DATA_MANIPULATION": 4, "COMMAND_INJECTION": 4, "EXFILTRATION": None}


def test_thesis_worked_example(demo):
    """Sec. dataflow: MF1 35/60 %, TTMI 45 min, restoration 15:15, MFCR 3/4, 1 COY degraded."""
    fusion, indicators = demo
    state = fusion.update([incident("SAT-KA-01", EffectType.ACM_MANIPULATION, 0.45)], START)
    picture = indicators.update(state)
    mf1 = picture.functions[0]
    assert mf1.function.id == "MF1"
    assert round(mf1.capability * 100) == 35
    assert mf1.ttmi == 45 * MIN
    assert mf1.restoration_at == START + 120 * MIN and mf1.late
    assert picture.met == 3 and picture.mfcr == 0.75
    assert picture.crossed == ("MF1",)
    assert state.statuses["UNIT-1COY"] is Status.AMBER


def test_function_threshold_hysteresis(demo):
    fusion, indicators = demo

    def below(severity):  # capability of MF3 is 1 - severity, minimum 0.8
        return indicators.update(fusion.update(
            [incident("GNSS-RX-1COY", EffectType.JAMMING, severity)], START))["MF3"].below

    assert [below(s) for s in (0.2, 0.21, 0.18, 0.15)] == [False, True, True, False]


def test_decision_points(demo):
    f = {f.id: f for f in mission_functions(load_topology(TOPOLOGY))}
    at = lambda hour, minute=0: dt.datetime(2026, 12, 1, hour, minute, tzinfo=dt.timezone.utc)
    assert next_decision_point(f["MF2"], H_HOUR, at(13, 15))[1] == at(14)
    assert next_decision_point(f["MF2"], H_HOUR, at(14, 30))[1] == at(14, 30)  # inside the window
    assert next_decision_point(f["MF2"], H_HOUR, at(15, 1)) == (None, None)
    assert next_decision_point(f["MF4"], H_HOUR, at(13)) == (None, at(13))     # continuous


def test_ttmi_only_below_minimum_and_order_by_urgency(demo):
    fusion, indicators = demo
    picture = indicators.update(fusion.update([
        incident("SAT-KA-01", EffectType.ACM_MANIPULATION, 0.6),
        incident("GNSS-RX-1COY", EffectType.JAMMING, 0.8),
    ], START))
    # MF4 is needed now, MF1 in 45 min, MF3 has no decision point left, MF2 is unaffected.
    assert [r.function.id for r in picture.functions] == ["MF4", "MF1", "MF3", "MF2"]
    assert [r.ttmi for r in picture.functions] == [0 * MIN, 45 * MIN, None, None]
    assert picture["MF2"].restoration_at is None and not picture["MF2"].late


def test_latest_restoration_estimate_is_used(demo):
    fusion, indicators = demo
    picture = indicators.update(fusion.update([
        incident("SAT-KA-01", EffectType.ACM_MANIPULATION, 0.6),
        incident("VSAT-1COY", EffectType.MALWARE_WIPER, 1.0),
    ], START))
    assert picture["MF1"].restoration_at == START + dt.timedelta(hours=24)


def test_noise_does_not_refresh_data_age(demo):
    fusion, indicators = demo
    attack = incident("SAT-KA-01", EffectType.ACM_MANIPULATION, 0.6)
    noise = incident("SATCOM-GS-01", EffectType.EXFILTRATION, 0.3, at=START + 5 * MIN)
    indicators.update(fusion.update([attack], START))
    now = START + 6 * MIN
    mf1 = indicators.update(fusion.update([attack, noise], now))["MF1"]
    assert mf1.data_age(now) == 6 * MIN
    assert mf1.causes == ("SAT-KA-01",)


# --- reference scenario -----------------------------------------------------

def test_scenario_matches_ground_truth():
    sc = load_scenario(TIMELINE, start=START)
    assert sc.h_hour == H_HOUR
    expected = {c.t: c.statuses for c in sc.expected}
    got = {t: {u: s.statuses[u] for u in expected[t]} for t, s, _ in replay(sc, CFG, expected)}
    assert got == expected


def test_merge_alerts_renews_and_splits():
    sc = load_scenario(TIMELINE, start=START)
    incidents = merge_alerts(a.alert for a in sc.alerts)
    assert len(incidents) == 4  # 18 alerts
    acm = next(i for i in incidents if i.effect is EffectType.ACM_MANIPULATION)
    assert (acm.severity, len(acm.alert_ids)) == (0.6, 7)
    late = copy.copy(sc.alerts[0].alert)
    object.__setattr__(late, "timestamp", START + 60 * MIN)
    assert len(merge_alerts([*(a.alert for a in sc.alerts), late])) == 5


def test_assess_cli(capsys):
    assert assess_main([str(TIMELINE)]) == 0
    assert "14/14" in capsys.readouterr().out
