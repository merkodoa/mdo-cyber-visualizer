"""Ingestion, simulator, CoT translation and the live pipeline."""

import asyncio
import datetime as dt
import json
import xml.etree.ElementTree as ET
from dataclasses import replace
from pathlib import Path

import pytest

from engine.alerts import alert_to_dict, parse_alert
from engine.assess import START
from engine.config import load_config
from engine.eventlog import EventLog
from engine.ingest import Ingestor, Outcome
from engine.main import Pipeline, main, replay, run
from engine.model import AlertState, Status
from engine.scenario import load_scenario
from engine.simulator import ScenarioClock, ScenarioSimulator
from engine.topology import load_topology
from engine.translator import percent

ROOT = Path(__file__).resolve().parent.parent
TOPOLOGY = ROOT / "scenarios" / "demo_topology.yaml"
TIMELINE = ROOT / "scenarios" / "demo_timeline.yaml"
CFG = replace(load_config(), domain_callsigns={})  # independent of the local TAK callsigns
SEC = dt.timedelta(seconds=1)


def raw(n, t=0, **kw):
    return {"alert_id": f"a{n}", "timestamp": (START + t * SEC).isoformat(), "source": "siem",
            "target_asset": "SAT-KA-01", "effect": "ACM_MANIPULATION", "severity": 0.6, "confidence": 0.9,
            "ttl": 30, **kw}


@pytest.fixture
def ingestor():
    return Ingestor(load_topology(TOPOLOGY), CFG)


@pytest.fixture
def scenario():
    return load_scenario(TIMELINE, start=START)


def picture_at(scenario, t, cfg=CFG):
    pipeline = Pipeline(scenario, cfg, EventLog())
    messages = replay(pipeline, scenario, t)
    return pipeline, messages


# --- ingestion --------------------------------------------------------------

def test_alerts_merge_into_one_incident(ingestor):
    assert ingestor.submit(raw(1, 0, severity=0.3)).outcome is Outcome.OPENED
    assert ingestor.submit(raw(2, 10, severity=0.6)).outcome is Outcome.MERGED
    assert ingestor.submit(raw(3, 20, severity=0.4)).outcome is Outcome.MERGED
    (i,) = ingestor.active(START + 49 * SEC)
    assert (i.severity, i.first_seen, i.last_seen) == (0.6, START, START + 20 * SEC)
    assert ingestor.active(START + 50 * SEC) == []  # ttl counts from the last alert


def test_correlation_window(ingestor):
    ingestor.submit(raw(1, 0, ttl=5))
    assert ingestor.submit(raw(2, 60, ttl=5)).outcome is Outcome.MERGED  # expired, but inside the window
    assert ingestor.submit(raw(3, 121, ttl=200)).outcome is Outcome.OPENED
    assert ingestor.submit(raw(4, 300, ttl=5)).outcome is Outcome.MERGED  # still active


@pytest.mark.parametrize("change,outcome", [
    ({"alert_id": "a1"}, Outcome.DUPLICATE),
    ({"confidence": 0.1}, Outcome.LOW_CONFIDENCE),
    ({"target_asset": "NOPE"}, Outcome.INVALID),
    ({"severity": 7}, Outcome.INVALID),
    ({"state": "closed"}, Outcome.INVALID),
    ({"effect": "JAMMING", "state": "resolved"}, Outcome.NO_INCIDENT),
])
def test_alerts_that_do_not_change_the_picture(ingestor, change, outcome):
    ingestor.submit(raw(1))
    result = ingestor.submit({**raw(2, 1), **change})
    assert result.outcome is outcome and not result.changes_picture
    assert len(ingestor.active(START + SEC)) == 1


def test_containment_and_resolution(ingestor):
    ingestor.submit(raw(1))
    assert ingestor.submit(raw(2, 10, state="contained")).outcome is Outcome.CONTAINED
    (i,) = ingestor.active(START + 10 * SEC)
    assert i.state is AlertState.CONTAINED and i.severity == 0.6  # contained is not yet restored
    assert ingestor.submit(raw(3, 20, state="resolved")).outcome is Outcome.RESOLVED
    assert ingestor.active(START + 20 * SEC) == []
    assert ingestor.submit(raw(4, 25)).outcome is Outcome.OPENED


def test_alert_state_roundtrip():
    alert = parse_alert(raw(1, state="contained"))
    assert parse_alert(alert_to_dict(alert)) == alert


# --- simulator --------------------------------------------------------------

def test_clock_speed_and_hold():
    t = [100.0]
    clock = ScenarioClock(START, speed=10, hold_at=50, timer=lambda: t[0])
    t[0] += 2
    assert clock.now() == START + 20 * SEC
    assert clock.seconds_until(START + 40 * SEC) == pytest.approx(2)
    assert clock.seconds_until(START + 51 * SEC) == float("inf")
    t[0] += 100
    assert clock.now() == START + 50 * SEC


def test_simulator_replays_every_alert_in_order(scenario):
    async def collect():
        return [a async for a in ScenarioSimulator(scenario, ScenarioClock(START, speed=5000)).alerts()]
    got = asyncio.run(collect())
    assert got == [alert_to_dict(a.alert) for a in scenario.alerts]


# --- translation ------------------------------------------------------------

def test_baseline_shows_only_units_and_functions(scenario):
    pipeline, _ = picture_at(scenario, 5)
    assert sorted({o.kind for o in pipeline.objects.values()}) == ["function", "mfcr", "status", "unit"]
    assert pipeline.objects["UNIT-1COY.status"].stroke == CFG.status_argb(Status.GREEN)


def test_picture_during_attack(scenario):
    objects = picture_at(scenario, 75)[0].objects
    assert objects["UNIT-1COY.status"].stroke == CFG.status_argb(Status.RED)
    assert objects["UNIT-1COY.status"].callsign == "1 INF COY - NON-OPERATIONAL"
    assert objects["UNIT-LOG-PLT.status"].stroke == CFG.status_argb(Status.AMBER)
    assert objects["MFCR"].callsign == "MFCR 1/4"
    assert objects["MF1"].callsign == "MF1 C2 LINK 20/60% TTMI 44m!"
    # The satellite has no location: it is represented by its ground station.
    assert "SAT-KA-01" not in objects and "SATCOM-GS-01" in objects
    assert "SATCOM-GS-01.UNIT-1COY.link" in objects
    # The exfiltration attempt is noise.
    assert not any("EXFILTRATION" in uid for uid in objects)
    for text in ("14:00", "44 min", "15:15 (after it is needed)", "HF radio", "As of 13:16", "SAT-KA-01"):
        assert text in objects["MF1"].remarks


def test_functions_are_listed_by_urgency(scenario):
    objects = picture_at(scenario, 75)[0].objects
    column = sorted((o for o in objects.values() if o.kind in ("function", "mfcr")), key=lambda o: -o.position[0])
    assert [o.uid for o in column] == ["MFCR", "MF4", "MF1", "MF2", "MF3"]


def test_equipment_of_a_unit_does_not_hide_it(scenario):
    objects = picture_at(scenario, 100)[0].objects
    assert "GNSS-RX-1COY" not in objects
    assert "GNSS-RX-1COY.JAMMING" in objects
    assert objects["GNSS-RX-1COY.JAMMING.area"].radius_m == 5000


def test_percent_never_hides_a_shortfall():
    assert percent(0.599) == 59 and percent(0.6) == 60 and percent(1 - 0.71) == 29


def test_domain_users_get_workaround_without_cause(scenario):
    cfg = replace(CFG, domain_callsigns={"logistics": ("LOG-1",)})
    o = picture_at(scenario, 75, cfg)[0].objects["MF2.logistics"]
    assert o.callsign == "RESUPPLY DEGRADED"
    assert "road convoy" in o.remarks and "Cause" not in o.remarks and "SCADA" not in o.remarks
    event = ET.fromstring(o.to_xml(START, 30))
    assert [d.get("callsign") for d in event.findall("detail/marti/dest")] == ["LOG-1"]


def test_xml_is_valid_and_expires(scenario):
    for o in picture_at(scenario, 100)[0].objects.values():
        event = ET.fromstring(o.to_xml(START, CFG.stale_s))
        assert event.get("uid") == o.uid
        assert event.get("stale") == "2026-12-01T13:15:30.000Z"
        assert event.find("detail/contact").get("callsign") and event.find("detail/remarks").text


def test_drawings_are_above_the_terrain(scenario):
    """At altitude 0 WinTAK hides them under the ground as soon as the map is tilted."""
    for o in picture_at(scenario, 100)[0].objects.values():
        event = ET.fromstring(o.to_xml(START, 30))
        if o.kind in ("status", "ew_area", "link"):
            assert float(event.find("point").get("hae")) == 200
        for link in event.findall("detail/link[@point]"):
            assert link.get("point").endswith(",200.0")


# --- pipeline ---------------------------------------------------------------

def test_only_changes_are_sent(scenario):
    pipeline, _ = picture_at(scenario, 45)
    now = START + 45 * SEC
    assert not pipeline.due(now)
    assert pipeline.update(now) == []
    assert {m.reason for m in pipeline.update(now, full=True)} == {"heartbeat"}


def test_objects_are_removed_after_recovery(scenario):
    pipeline, messages = picture_at(scenario, 150)
    removed = {m.uid for m in messages if m.reason == "delete"}
    assert {"SAT-KA-01.ACM_MANIPULATION", "SATCOM-GS-01", "GNSS-RX-1COY.JAMMING.area"} <= removed
    assert not removed & pipeline.objects.keys()


def test_notifications(scenario):
    texts = [m.text for m in picture_at(scenario, 150)[1] if m.kind == "chat"]
    assert texts[0] == ("1 INF COY degraded; 1 of 4 mission functions below threshold; "
                        "MF1 C2 LINK: impact in 45 min, restoration est. 15:15")
    assert "MF2 RESUPPLY" in texts[2]  # the function that has just failed is always named
    assert texts[-1] == "All mission functions at or above threshold"


def test_log_contains_alerts_and_transitions(scenario):
    records = picture_at(scenario, 150)[0].log.records
    assert sum(r["event"] == "alert" for r in records) == 24
    unit = [(r["old"], r["new"]) for r in records if r["event"] == "status" and r["node"] == "UNIT-1COY"]
    assert unit == [("green", "amber"), ("amber", "red"), ("red", "amber"), ("amber", "green")]


def test_dry_run_cli(capsys):
    assert main([str(TIMELINE), "--hold-at", "75", "--dry-run"]) == 0
    lines = capsys.readouterr().out.splitlines()
    assert all(ET.fromstring(line).tag == "event" for line in lines) and len(lines) > 10


class FakeServer:
    """Accepts TCP clients and records the events of each connection; closes the first one early."""

    def __init__(self, drop_first_after=None):
        self.connections, self.drop_first_after = [], drop_first_after

    async def handle(self, reader, writer):
        events = []
        self.connections.append(events)
        first = len(self.connections) == 1
        buffer = b""
        while data := await reader.read(65536):
            buffer += data
            *complete, buffer = buffer.split(b"</event>")
            events += [ET.fromstring(c + b"</event>") for c in complete]
            if first and self.drop_first_after and len(events) >= self.drop_first_after:
                break
        writer.close()


async def run_against(server, scenario, log, speed=60.0):
    tcp = await asyncio.start_server(server.handle, "127.0.0.1", 0)
    port = tcp.sockets[0].getsockname()[1]
    clock = ScenarioClock(scenario.start, speed)
    config = {"COT_URL": f"tcp://127.0.0.1:{port}"}
    await run(Pipeline(scenario, CFG, log), ScenarioSimulator(scenario, clock), clock, config, stop_at=300)
    await asyncio.sleep(0.1)
    tcp.close()


def test_live_run_over_tcp(scenario, tmp_path):
    server, log = FakeServer(), EventLog(tmp_path / "run.jsonl")
    asyncio.run(run_against(server, scenario, log))
    log.close()
    (events,) = server.connections
    assert events[0].get("uid") == "MDO-ENGINE"  # presence first
    rings = [e.find("detail/strokeColor").get("value") for e in events if e.get("uid") == "UNIT-1COY.status"]
    assert {str(CFG.status_argb(Status.RED)), str(CFG.status_argb(Status.AMBER))} <= set(rings)
    deleted = {e.find("detail/link").get("uid") for e in events if e.get("type") == "t-x-d-d"}
    assert {"UNIT-1COY", "UNIT-1COY.status", "MF1", "MFCR"} <= deleted  # the map is left clean
    assert events[-1].find("detail/link").get("uid") == "MDO-ENGINE"  # including the engine itself
    records = [json.loads(line) for line in (tmp_path / "run.jsonl").read_text(encoding="utf-8").splitlines()]
    sent = [r for r in records if r["event"] == "cot"]
    assert len(sent) == len(events)
    latencies = [r["latency_ms"] for r in sent if r["latency_ms"] is not None]
    assert latencies and max(latencies) < 2000  # NFR1


def test_reconnects_and_resends_the_picture(scenario):
    server, log = FakeServer(drop_first_after=6), EventLog()
    asyncio.run(run_against(server, scenario, log))
    assert len(server.connections) >= 2
    second = [e.get("uid") for e in server.connections[1]]
    assert second[0] == "MDO-ENGINE"
    assert {"UNIT-1COY", "UNIT-1COY.status", "MFCR", "MF1"} <= set(second)
    assert [r["state"] for r in log.records if r["event"] == "connection"][:3] == [
        "connected", "disconnected", "connected"]


def test_unexpected_error_is_not_hidden(scenario):
    class Broken:
        async def alerts(self):
            raise RuntimeError("adapter failed")
            yield

    async def go():
        tcp = await asyncio.start_server(FakeServer().handle, "127.0.0.1", 0)
        clock = ScenarioClock(START)
        url = f"tcp://127.0.0.1:{tcp.sockets[0].getsockname()[1]}"
        await run(Pipeline(scenario, CFG, EventLog()), Broken(), clock, {"COT_URL": url})

    with pytest.raises(RuntimeError, match="adapter failed"):
        asyncio.run(asyncio.wait_for(go(), 5))
