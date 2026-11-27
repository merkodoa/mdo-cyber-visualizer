"""Minimal Cursor on Target (CoT) event builder.

Kept independent of PyTAK so it can be unit-tested and reused by the
translator in later phases.
"""

from __future__ import annotations

import datetime as dt
import xml.etree.ElementTree as ET
from dataclasses import dataclass, field

COT_TIME_FMT = "%Y-%m-%dT%H:%M:%S.%fZ"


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
