import datetime as dt
import xml.etree.ElementTree as ET
from pathlib import Path

from engine.cot import CotEvent
from engine.hello_cot import demo_events
from engine.topology import impacted_units, load_topology

ROOT = Path(__file__).resolve().parent.parent


def test_cot_event_structure():
    now = dt.datetime(2026, 11, 27, 12, 0, 0, tzinfo=dt.timezone.utc)
    ev = CotEvent(uid="X", cot_type="a-f-G-U-C-I", lat=52.0, lon=21.0, callsign="TEST",
                  stale_seconds=60, links=[("Y", "a-f-G-I", "p-p")])
    root = ET.fromstring(ev.to_xml(now))
    assert root.tag == "event"
    assert root.get("type") == "a-f-G-U-C-I"
    assert root.get("time") == "2026-11-27T12:00:00.000Z"
    assert root.get("stale") == "2026-11-27T12:01:00.000Z"
    assert root.find("point").get("lat") == "52.000000"
    assert root.find("detail/contact").get("callsign") == "TEST"
    assert root.find("detail/link").get("uid") == "Y"


def test_demo_events_are_valid_xml():
    for ev in demo_events(30):
        ET.fromstring(ev.to_xml())


def test_demo_topology_loads_and_propagates():
    g = load_topology(ROOT / "scenarios" / "demo_topology.yaml")
    assert g.number_of_nodes() == 17  # incl. LOG-DB-01 (phase 5)
    # Losing the satellite should reach the infantry company, not the logistics platoon.
    assert impacted_units(g, "SAT-KA-01") == ["UNIT-1COY"]
    assert impacted_units(g, "RAIL-SCADA-01") == ["UNIT-LOG-PLT"]
