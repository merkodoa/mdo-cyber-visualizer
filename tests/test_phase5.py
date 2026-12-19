"""Phase 5: evaluation scenarios, repeated sensor reports and alert reduction (NFR3)."""

import datetime as dt
import xml.etree.ElementTree as ET
from dataclasses import replace
from pathlib import Path

import pytest

from engine.assess import H_HOUR
from engine.config import load_config
from engine.eventlog import EventLog
from engine.evaluate import TARGET, evaluate, main as evaluate_main
from engine.main import Pipeline, replay
from engine.scenario import ScenarioError, load_scenario

ROOT = Path(__file__).resolve().parent.parent
SCENARIOS = sorted((ROOT / "scenarios").glob("eval_*.yaml"))
CFG = replace(load_config(), domain_callsigns={})


def write(tmp_path, alerts: str, extra: str = "") -> Path:
    (tmp_path / "demo_topology.yaml").write_text((ROOT / "scenarios" / "demo_topology.yaml").read_text("utf-8"), "utf-8")
    path = tmp_path / "t.yaml"
    path.write_text(f"scenario: t\ntopology: demo_topology.yaml\n{extra}alerts:\n{alerts}", "utf-8")
    return path


def test_repeated_report_expands_into_alerts(tmp_path):
    sc = load_scenario(write(tmp_path, "  - {t: 10, every: 5, until: 30, source: s, target_asset: VSAT-1COY, "
                                       "effect: JAMMING, severity: 0.5, confidence: 0.9, ttl: 10}\n"), start=H_HOUR)
    assert [a.t for a in sc.alerts] == [10, 15, 20, 25, 30]
    assert len({a.alert.alert_id for a in sc.alerts}) == 5
    assert sc.alerts[-1].alert.timestamp == H_HOUR + dt.timedelta(seconds=30)


@pytest.mark.parametrize("bad", ["every: 0, until: 30", "every: 5, until: 5"])
def test_invalid_repetition(tmp_path, bad):
    with pytest.raises(ScenarioError):
        load_scenario(write(tmp_path, f"  - {{t: 10, {bad}, source: s, target_asset: VSAT-1COY, effect: JAMMING, "
                                      "severity: 0.5, confidence: 0.9, ttl: 10}\n"))


def test_start_follows_h_hour(tmp_path):
    sc = load_scenario(write(tmp_path, "  []\n", "starts_at_h_plus_min: 30\n"), h_hour=H_HOUR)
    assert sc.start == H_HOUR + dt.timedelta(minutes=30) and sc.h_hour == H_HOUR


@pytest.mark.parametrize("path", SCENARIOS, ids=lambda p: p.stem)
def test_evaluation_scenario_meets_ground_truth_and_reduction(path):
    r = evaluate(load_scenario(path, h_hour=H_HOUR), CFG)
    assert r.checked >= 5 and not r.wrong
    assert r.reduction >= TARGET
    assert r.outcomes.get("invalid", 0) == 0


def test_scenarios_cover_all_effects():
    effects = set()
    for path in SCENARIOS:
        effects |= set(evaluate(load_scenario(path, h_hour=H_HOUR), CFG).effects)
    effects |= {a.alert.effect.value for a in load_scenario(ROOT / "scenarios" / "demo_timeline.yaml").alerts}
    assert effects == {"DENIAL_OF_SERVICE", "JAMMING", "ACM_MANIPULATION", "SPOOFING", "MALWARE_WIPER",
                       "DATA_MANIPULATION", "COMMAND_INJECTION", "EXFILTRATION"}


def test_evaluate_command(capsys):
    assert evaluate_main([]) == 0
    assert "eval-quick-recovery" in capsys.readouterr().out
    assert evaluate_main([str(ROOT / "scenarios" / "demo_timeline.yaml")]) == 1  # 24 alerts only: below 90 %


def picture(name: str, t: float):
    sc = load_scenario(ROOT / "scenarios" / name, h_hour=H_HOUR)
    pipeline = Pipeline(sc, CFG, EventLog())
    replay(pipeline, sc, t)
    return pipeline.objects


def remarks(o) -> str:
    return ET.fromstring(o.to_xml(H_HOUR, 30)).findtext("detail/remarks")


def test_quick_recovery_is_before_the_need():
    objects = picture("eval_quick_recovery.yaml", 50)
    assert "Restoration est. 13:30 (before it is needed)." in remarks(objects["MF2"])
    assert "!" not in objects["MF2"].callsign


def test_wiper_estimate_is_on_the_next_day():
    objects = picture("eval_wiper_injection.yaml", 30)
    assert "Restoration est. 13:30 +1d (after it is needed)." in remarks(objects["MF1"])


def test_spoofing_icon_becomes_confirmed():
    def icon(t):
        return next(o for o in picture("eval_spoofing_data.yaml", t).values() if o.kind == "incident"
                    and "SPOOFING" in o.uid.upper()).icon
    assert icon(30).endswith("_suspected.png") and not icon(100).endswith("_suspected.png")
