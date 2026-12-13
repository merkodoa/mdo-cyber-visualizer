"""Cursor on Target (CoT) event builders, independent of PyTAK.

The XML structures below were checked in WinTAK-CIV (engine/verify_cot.py).
"""

from __future__ import annotations

import datetime as dt
import uuid
import xml.etree.ElementTree as ET
from dataclasses import dataclass, field

COT_TIME_FMT = "%Y-%m-%dT%H:%M:%S.%fZ"
CHAT_ROOM = "All Chat Rooms"


def cot_time(t: dt.datetime) -> str:
    """Format a timestamp in the UTC form TAK clients expect."""
    return t.astimezone(dt.timezone.utc).strftime(COT_TIME_FMT)[:-4] + "Z"


@dataclass
class CotEvent:
    uid: str
    cot_type: str  # e.g. "a-f-G-U-C-I" (friendly ground infantry)
    lat: float
    lon: float
    callsign: str
    hae: float = 0.0
    ce: float = 10.0
    le: float = 10.0
    how: str = "m-g"  # machine-generated
    stale_seconds: int = 60
    remarks: str | None = None
    links: list[tuple[str, str, str]] = field(default_factory=list)  # (uid, type, relation)

    def to_xml(self, now: dt.datetime | None = None) -> bytes:
        now = now or dt.datetime.now(dt.timezone.utc)
        event = ET.Element(
            "event",
            {
                "version": "2.0",
                "uid": self.uid,
                "type": self.cot_type,
                "how": self.how,
                "time": cot_time(now),
                "start": cot_time(now),
                "stale": cot_time(now + dt.timedelta(seconds=self.stale_seconds)),
            },
        )
        ET.SubElement(
            event,
            "point",
            {
                "lat": f"{self.lat:.6f}",
                "lon": f"{self.lon:.6f}",
                "hae": f"{self.hae:.1f}",
                "ce": f"{self.ce:.1f}",
                "le": f"{self.le:.1f}",
            },
        )
        detail = ET.SubElement(event, "detail")
        ET.SubElement(detail, "contact", {"callsign": self.callsign})
        if self.remarks:
            ET.SubElement(detail, "remarks").text = self.remarks
        for uid, link_type, relation in self.links:
            ET.SubElement(detail, "link", {"uid": uid, "type": link_type, "relation": relation})
        return ET.tostring(event, encoding="utf-8", xml_declaration=False)


def new_event(uid: str, cot_type: str, lat: float, lon: float, now: dt.datetime, stale_s: float,
              how: str = "m-g", hae: float = 0.0) -> tuple[ET.Element, ET.Element]:
    """Event with a point; returns (event, detail) so that the caller can fill in the detail.

    Drawings (circles, lines) need ``hae`` above the terrain: as soon as the map is tilted,
    WinTAK draws them at that altitude and the ground hides them (checked 2026-12-13;
    neither an unknown altitude nor <tog> helps). Markers are always visible.
    """
    event = ET.Element("event", {
        "version": "2.0", "uid": uid, "type": cot_type, "how": how,
        "time": cot_time(now), "start": cot_time(now),
        "stale": cot_time(now + dt.timedelta(seconds=stale_s)),
    })
    ET.SubElement(event, "point", {"lat": f"{lat:.6f}", "lon": f"{lon:.6f}",
                                   "hae": f"{hae:.1f}", "ce": "10.0", "le": "10.0"})
    return event, ET.SubElement(event, "detail")


def add_line(detail: ET.Element, points, hae: float, stroke: int, weight: float = 3.0) -> None:
    """Polyline drawing (type u-d-f)."""
    for lat, lon in points:
        ET.SubElement(detail, "link", {"point": f"{lat:.6f},{lon:.6f},{hae:.1f}"})
    ET.SubElement(detail, "strokeColor", {"value": str(stroke)})
    ET.SubElement(detail, "strokeWeight", {"value": f"{weight:.1f}"})


def kml_colour(signed_argb: int) -> str:
    """ARGB signed int -> colour string for the KmlStyle inside <shape>.

    Standard KML uses aabbggrr, but WinTAK-CIV reads this value as aarrggbb:
    with aabbggrr, red rendered blue and amber light blue (checked 2026-12-10).
    """
    return f"{signed_argb & 0xFFFFFFFF:08x}"


def add_circle(detail: ET.Element, uid: str, radius_m: float, stroke: int, fill: int = 0,
               weight: float = 4.0) -> None:
    """Circle drawing (type u-d-c-c); colours are signed ARGB, fill 0 = transparent."""
    shape = ET.SubElement(detail, "shape")
    ET.SubElement(shape, "ellipse", {"major": f"{radius_m:.1f}", "minor": f"{radius_m:.1f}", "angle": "360"})
    # Same colours as a KML style, the way ATAK itself encodes drawn circles.
    style_link = ET.SubElement(shape, "link", {"uid": f"{uid}.Style", "type": "b-x-KmlStyle", "relation": "p-c"})
    style = ET.SubElement(style_link, "Style")
    line_style = ET.SubElement(style, "LineStyle")
    ET.SubElement(line_style, "color").text = kml_colour(stroke)
    ET.SubElement(line_style, "width").text = f"{weight:.1f}"
    ET.SubElement(ET.SubElement(style, "PolyStyle"), "color").text = kml_colour(fill)
    ET.SubElement(detail, "strokeColor", {"value": str(stroke)})
    ET.SubElement(detail, "strokeWeight", {"value": f"{weight:.1f}"})
    ET.SubElement(detail, "fillColor", {"value": str(fill)})


def presence_event(uid: str, callsign: str, lat: float, lon: float, now: dt.datetime, stale_s: float,
                   remarks: str) -> ET.Element:
    """Identify the engine to OTS before sending anything else.

    OpenTAKServer treats the first CoT with a <contact> on a TCP connection as the
    client's own position report: it registers that uid as an EUD and, when the
    connection closes, broadcasts a disconnect for it. Without this message the
    first object of every run would be taken for the client itself.
    """
    event, detail = new_event(uid, "a-f-G-U-C", lat, lon, now, stale_s, how="h-g-i-g-o")
    ET.SubElement(detail, "takv", {"device": "MDO engine", "platform": "MDO-CyberVis",
                                   "os": "Windows", "version": "0.1"})
    ET.SubElement(detail, "contact", {"callsign": callsign, "endpoint": "*:-1:stcp"})
    ET.SubElement(detail, "remarks").text = remarks
    return event


def chat_event(sender_uid: str, sender_callsign: str, text: str, now: dt.datetime) -> ET.Element:
    """GeoChat message to all clients."""
    message_id = str(uuid.uuid4())
    event = ET.Element("event", {
        "version": "2.0", "uid": f"GeoChat.{sender_uid}.{CHAT_ROOM}.{message_id}", "type": "b-t-f",
        "how": "h-g-i-g-o", "time": cot_time(now), "start": cot_time(now),
        "stale": cot_time(now + dt.timedelta(days=1)),
    })
    ET.SubElement(event, "point", {"lat": "0.0", "lon": "0.0", "hae": "9999999.0",
                                   "ce": "9999999.0", "le": "9999999.0"})
    detail = ET.SubElement(event, "detail")
    chat = ET.SubElement(detail, "__chat", {
        "parent": "RootContactGroup", "groupOwner": "false", "messageId": message_id,
        "chatroom": CHAT_ROOM, "id": CHAT_ROOM, "senderCallsign": sender_callsign,
    })
    ET.SubElement(chat, "chatgrp", {"uid0": sender_uid, "uid1": CHAT_ROOM, "id": CHAT_ROOM})
    ET.SubElement(detail, "link", {"uid": sender_uid, "type": "a-f-G-U-C", "relation": "p-p"})
    ET.SubElement(detail, "remarks", {"source": f"BAO.F.ATAK.{sender_uid}", "to": CHAT_ROOM,
                                      "time": cot_time(now)}).text = text
    return event


def delete_event(target_uid: str, now: dt.datetime) -> ET.Element:
    """Remove an object from the clients' maps instead of waiting for it to go stale."""
    event, detail = new_event(str(uuid.uuid4()), "t-x-d-d", 0.0, 0.0, now, 20, how="h-g-i-g-o")
    ET.SubElement(detail, "link", {"uid": target_uid, "relation": "none", "type": "none"})
    ET.SubElement(detail, "__forcedelete")
    return event
