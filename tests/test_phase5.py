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


# --- post-quantum TLS -----------------------------------------------------

import asyncio  # noqa: E402
import ssl  # noqa: E402

from engine.assess import START  # noqa: E402
from engine.main import ConnectionConfigError, run  # noqa: E402
from engine.simulator import ScenarioClock, ScenarioSimulator  # noqa: E402
from engine.tls import configure  # noqa: E402
from tests.test_phase3 import TIMELINE, FakeServer  # noqa: E402
from tests.test_phase4 import pki, run_tls, tls_config  # noqa: E402,F401

needs_pq = pytest.mark.skipif(not hasattr(ssl.SSLContext, "set_groups")
                              or "X25519MLKEM768" not in ssl.create_default_context().get_groups(),
                              reason="needs Python 3.15 with OpenSSL 3.5")


@pytest.fixture
def demo():
    return load_scenario(TIMELINE, start=START)


def connection(log: EventLog) -> dict:
    return next(r for r in log.records if r["event"] == "connection" and r["state"] == "connected")


@needs_pq
def test_hybrid_key_exchange_by_default(pki, demo):
    log = EventLog()
    run_tls(pki, demo, log)
    tls = connection(log)["tls"]
    assert tls["version"] == "TLSv1.3" and tls["group"] == "X25519MLKEM768" and tls["post_quantum"] == "yes"


@needs_pq
def test_engine_refuses_a_server_without_post_quantum(pki, demo):
    """With PYTAK_TLS_GROUPS = X25519MLKEM768 a classical-only server gets nothing."""
    log, server = EventLog(), FakeServer()

    async def go():
        ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        ctx.verify_mode = ssl.CERT_REQUIRED
        ctx.load_cert_chain(pki / "opentakserver.pem", pki / "opentakserver.key")
        ctx.load_verify_locations(pki / "ca.pem")
        ctx.set_groups("x25519:secp256r1")  # like OpenSSL 3.0
        tls = await asyncio.start_server(server.handle, "127.0.0.1", 0, ssl=ctx)
        clock = ScenarioClock(demo.start, 60)
        await run(Pipeline(demo, CFG, log), ScenarioSimulator(demo, clock), clock,
                  tls_config(pki, tls, PYTAK_TLS_GROUPS="X25519MLKEM768"), stop_at=150)

    with pytest.raises(TimeoutError):
        asyncio.run(asyncio.wait_for(go(), 3))
    states = [r["state"] for r in log.records if r["event"] == "connection"]
    assert states and set(states) == {"disconnected"} and not server.connections


def test_unknown_group_stops_the_engine(pki, demo):
    with pytest.raises(ConnectionConfigError):
        run_tls(pki, demo, EventLog(), PYTAK_TLS_GROUPS="NO-SUCH-GROUP")


def test_groups_need_tls_1_3():
    ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    configure(ctx, None)
    assert ctx.minimum_version != ssl.TLSVersion.TLSv1_3
    if hasattr(ctx, "set_groups"):
        configure(ctx, "x25519")
        assert ctx.minimum_version == ssl.TLSVersion.TLSv1_3


def test_cause_of_a_suspected_incident_is_marked():
    """A capability that rests on a low-confidence incident says so in the remarks."""
    import datetime as dt
    from engine.assess import H_HOUR
    from engine.config import load_config
    from engine.indicators import IndicatorEngine
    from engine.model import EffectType, Incident
    from engine.propagation import FusionEngine
    from engine.topology import load_topology
    from engine.translator import Translator

    g, cfg = load_topology("scenarios/demo_topology.yaml"), load_config()
    now = H_HOUR + dt.timedelta(minutes=75)
    for confidence, expected in ((0.5, "Cause: suspected ACM"), (0.9, "Cause: ACM")):
        i = Incident("SAT-KA-01", EffectType.ACM_MANIPULATION, 0.6, confidence, now, now, now + dt.timedelta(minutes=1))
        state = FusionEngine(g, cfg).update([i], now)
        objects = Translator(g, cfg, H_HOUR).translate(state, IndicatorEngine(g, H_HOUR, cfg.hysteresis).update(state))
        assert expected in objects["MF1"].remarks
