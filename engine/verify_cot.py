"""Send one row of the CoT mapping table (thesis Table tab:cot-mapping) at a time,
so that its rendering in WinTAK-CIV can be checked and documented.

Usage:
    python -m engine.verify_cot --list                    # show the available rows
    python -m engine.verify_cot --row unit                # send one row
    python -m engine.verify_cot --row status --color red  # resend the status ring in another colour
    python -m engine.verify_cot --row all                 # send the whole picture
    python -m engine.verify_cot --row dest --to ATAK-EMU  # directed delivery to one callsign
    python -m engine.verify_cot --row unit --dry-run      # print the XML, do not connect

Objects stay on the map for --stale seconds (default 600), except the
'stale' row, which expires after 30 s on purpose.
"""

from __future__ import annotations

import argparse
import asyncio
import datetime as dt
import sys
import uuid
import xml.etree.ElementTree as ET
from pathlib import Path

from engine.cot import cot_time
from engine.hello_cot import DEFAULT_CONFIG, load_config
from engine.iconset import ICON_TYPE, iconset_path

# Positions of the test picture (around Warsaw, same area as hello_cot).
UNIT = (52.2297, 21.0122)        # 1 INF COY
ASSET = (52.2530, 20.8990)       # SATCOM ground station
HQ = (52.2450, 21.0600)          # headquarters; the mission-function column sits east of it
EW_AREA = (52.2100, 20.9500)     # jamming area

# ARGB colours as signed 32-bit integers, as TAK expects.
def argb(a: int, r: int, g: int, b: int) -> int:
    value = (a << 24) | (r << 16) | (g << 8) | b
    return value - (1 << 32) if value >= (1 << 31) else value


COLOURS = {
    "green": argb(255, 0, 200, 0),
    "amber": argb(255, 255, 165, 0),
    "red": argb(255, 255, 0, 0),
}
EW_FILL = argb(64, 255, 0, 0)   # semi-transparent red
LINE = argb(255, 255, 255, 0)   # yellow dependency line

SENDER_UID = "MDO-ENGINE"
SENDER_CALLSIGN = "MDO ENGINE"


class Ctx:
    def __init__(self, now: dt.datetime, stale: int, colour: str, to: str | None,
                 target: str = "VERIFY-STALE-TEST"):
        self.now, self.stale, self.colour, self.to, self.target = now, stale, colour, to, target


def _event(ctx: Ctx, uid: str, cot_type: str, lat: float, lon: float,
           stale: int | None = None, how: str = "m-g") -> tuple[ET.Element, ET.Element]:
    stale_s = ctx.stale if stale is None else stale
    event = ET.Element("event", {
        "version": "2.0", "uid": uid, "type": cot_type, "how": how,
        "time": cot_time(ctx.now), "start": cot_time(ctx.now),
        "stale": cot_time(ctx.now + dt.timedelta(seconds=stale_s)),
    })
    ET.SubElement(event, "point", {"lat": f"{lat:.6f}", "lon": f"{lon:.6f}",
                                   "hae": "0.0", "ce": "10.0", "le": "10.0"})
    return event, ET.SubElement(event, "detail")


def _contact(detail: ET.Element, callsign: str) -> None:
    ET.SubElement(detail, "contact", {"callsign": callsign})


def _remarks(detail: ET.Element, text: str) -> None:
    ET.SubElement(detail, "remarks").text = text


def _kml_colour(signed_argb: int) -> str:
    """ARGB signed int -> colour string for the KmlStyle inside <shape>.

    Standard KML uses aabbggrr, but WinTAK-CIV reads this value as aarrggbb:
    with aabbggrr, red rendered blue and amber light blue (checked 2026-12-10).
    """
    return f"{signed_argb & 0xFFFFFFFF:08x}"


def presence(ctx: Ctx) -> ET.Element:
    """Identify the engine to OTS before sending anything else.

    OpenTAKServer treats the first CoT with a <contact> on a TCP connection as the
    client's own position report: it registers that uid as an EUD and, when the
    connection closes, broadcasts a disconnect for it. Without this message the
    first test object of every run would be taken for the client itself.
    """
    event, detail = _event(ctx, SENDER_UID, "a-f-G-U-C", HQ[0], HQ[1] - 0.01, how="h-g-i-g-o")
    ET.SubElement(detail, "takv", {"device": "MDO engine", "platform": "MDO-CyberVis",
                                   "os": "Windows", "version": "0.1"})
    ET.SubElement(detail, "contact", {"callsign": SENDER_CALLSIGN, "endpoint": "*:-1:stcp"})
    _remarks(detail, "MDO cyber-visualisation engine (sender of the test messages).")
    return event


def _circle(ctx: Ctx, uid: str, centre: tuple[float, float], radius_m: float, callsign: str,
            stroke: int, fill: int | None = None) -> ET.Element:
    event, detail = _event(ctx, uid, "u-d-c-c", *centre)
    fill_value = 0 if fill is None else fill  # 0 = fully transparent
    shape = ET.SubElement(detail, "shape")
    ET.SubElement(shape, "ellipse", {"major": f"{radius_m:.1f}", "minor": f"{radius_m:.1f}", "angle": "360"})
    # Same colours as a KML style, the way ATAK itself encodes drawn circles.
    style_link = ET.SubElement(shape, "link", {"uid": f"{uid}.Style", "type": "b-x-KmlStyle", "relation": "p-c"})
    style = ET.SubElement(style_link, "Style")
    line_style = ET.SubElement(style, "LineStyle")
    ET.SubElement(line_style, "color").text = _kml_colour(stroke)
    ET.SubElement(line_style, "width").text = "4.0"
    ET.SubElement(ET.SubElement(style, "PolyStyle"), "color").text = _kml_colour(fill_value)
    ET.SubElement(detail, "strokeColor", {"value": str(stroke)})
    ET.SubElement(detail, "strokeWeight", {"value": "4.0"})
    ET.SubElement(detail, "fillColor", {"value": str(fill_value)})
    _contact(detail, callsign)
    ET.SubElement(detail, "labels_on", {"value": "true"})
    return event


def _icon_marker(ctx: Ctx, uid: str, pos: tuple[float, float], icon: str, callsign: str,
                 remarks: str) -> ET.Element:
    event, detail = _event(ctx, uid, ICON_TYPE, *pos)
    ET.SubElement(detail, "usericon", {"iconsetpath": iconset_path(icon)})
    _contact(detail, callsign)
    _remarks(detail, remarks)
    return event


# ---------------------------------------------------------------- rows

def row_unit(ctx: Ctx) -> list[ET.Element]:
    event, detail = _event(ctx, "VERIFY-UNIT-1COY", "a-f-G-U-C-I", *UNIT)
    _contact(detail, "1 INF COY")
    _remarks(detail, "Row 1: unit rendered from the native CoT type.")
    return [event]


def row_status(ctx: Ctx) -> list[ET.Element]:
    state = {"green": "FULLY CAPABLE", "amber": "DEGRADED", "red": "NON-OPERATIONAL"}[ctx.colour]
    event = _circle(ctx, "VERIFY-UNIT-1COY.status", UNIT, 400, f"1 INF COY - {state}", COLOURS[ctx.colour])
    detail = event.find("detail")
    ET.SubElement(detail, "link", {"uid": "VERIFY-UNIT-1COY", "type": "a-f-G-U-C-I", "relation": "p-p"})
    _remarks(detail, "C2 data link (MF1) 35% (min. 60%). Affects resupply coordination at 14:00, "
                     "impact in 45 min. Restoration est. 15:15. As of 13:15. "
                     "Cause: ACM manipulation on SATCOM uplink SAT-KA-01.")
    return [event]


def row_asset(ctx: Ctx) -> list[ET.Element]:
    event, detail = _event(ctx, "VERIFY-SATCOM-GS", "a-f-G-I", *ASSET)
    _contact(detail, "SATCOM GS-01")
    _remarks(detail, "Row 3: physical asset (proxy location of the satellite link).")
    return [event]


def row_incident(ctx: Ctx) -> list[ET.Element]:
    pos = (ASSET[0] + 0.004, ASSET[1] + 0.006)
    return [_icon_marker(ctx, "VERIFY-INCIDENT-ACM", pos, "incident.png", "ACM MANIPULATION",
                         "Row 4: active incident with a custom icon. Confidence 0.9. As of 13:15.")]


def row_ew_area(ctx: Ctx) -> list[ET.Element]:
    event = _circle(ctx, "VERIFY-EW-AREA", EW_AREA, 2500, "JAMMING AREA", COLOURS["red"], EW_FILL)
    _remarks(event.find("detail"), "Row 5: EW effect area (GNSS jamming), semi-transparent fill.")
    return [event]


def row_link(ctx: Ctx) -> list[ET.Element]:
    # Variant A: <link> element inside the unit (relation to the asset).
    unit = row_unit(ctx)[0]
    ET.SubElement(unit.find("detail"), "link", {"uid": "VERIFY-SATCOM-GS", "type": "a-f-G-I", "relation": "p-p"})
    # Variant B: explicit polyline drawing between asset and unit.
    line, detail = _event(ctx, "VERIFY-DEPENDENCY-LINE", "u-d-f", *ASSET)
    for lat, lon in (ASSET, UNIT):
        ET.SubElement(detail, "link", {"point": f"{lat:.6f},{lon:.6f}"})
    ET.SubElement(detail, "strokeColor", {"value": str(LINE)})
    ET.SubElement(detail, "strokeWeight", {"value": "3.0"})
    _contact(detail, "DEPENDS ON")
    ET.SubElement(detail, "labels_on", {"value": "false"})
    _remarks(detail, "Row 6B: dependency drawn as a polyline (asset -> unit).")
    return row_asset(ctx) + [unit, line]


def row_mf(ctx: Ctx) -> list[ET.Element]:
    markers = [
        ("MF1", "MF1 C2 LINK 35/60% TTMI 45m",
         "BLOS C2 data link. Decision point: resupply coordination 14:00. "
         "Restoration est. 15:15 (after decision point). As of 13:15."),
        ("MF2", "MF2 RESUPPLY 100/70%",
         "Ammunition resupply (Class V). Above threshold. As of 13:15."),
    ]
    events = []
    for i, (mf_id, label, remarks) in enumerate(markers):
        pos = (HQ[0] - i * 0.006, HQ[1] + 0.02)  # a column east of the HQ, top = first to fail
        events.append(_icon_marker(ctx, f"VERIFY-{mf_id}", pos, "mission_function.png", label, remarks))
    return events


def row_mfcr(ctx: Ctx) -> list[ET.Element]:
    pos = (HQ[0] + 0.006, HQ[1] + 0.02)
    return [_icon_marker(ctx, "VERIFY-MFCR", pos, "mfcr.png", "MFCR 3/4",
                         "Mission function continuity rate: 3 of 4 functions at or above threshold. As of 13:15.")]


def row_chat(ctx: Ctx) -> list[ET.Element]:
    message_id = str(uuid.uuid4())
    room = "All Chat Rooms"
    event = ET.Element("event", {
        "version": "2.0", "uid": f"GeoChat.{SENDER_UID}.{room}.{message_id}", "type": "b-t-f",
        "how": "h-g-i-g-o", "time": cot_time(ctx.now), "start": cot_time(ctx.now),
        "stale": cot_time(ctx.now + dt.timedelta(days=1)),
    })
    ET.SubElement(event, "point", {"lat": "0.0", "lon": "0.0", "hae": "9999999.0",
                                   "ce": "9999999.0", "le": "9999999.0"})
    detail = ET.SubElement(event, "detail")
    chat = ET.SubElement(detail, "__chat", {
        "parent": "RootContactGroup", "groupOwner": "false", "messageId": message_id,
        "chatroom": room, "id": room, "senderCallsign": SENDER_CALLSIGN,
    })
    ET.SubElement(chat, "chatgrp", {"uid0": SENDER_UID, "uid1": room, "id": room})
    ET.SubElement(detail, "link", {"uid": SENDER_UID, "type": "a-f-G-U-C", "relation": "p-p"})
    ET.SubElement(detail, "remarks", {"source": f"BAO.F.ATAK.{SENDER_UID}", "to": room,
                                      "time": cot_time(ctx.now)}).text = (
        "1 of 4 mission functions below threshold; MF1 C2 link: impact in 45 min, restoration est. 15:15")
    return [event]


def row_stale(ctx: Ctx) -> list[ET.Element]:
    event, detail = _event(ctx, "VERIFY-STALE-TEST", "a-f-G-U-C-I", UNIT[0] - 0.01, UNIT[1], stale=30)
    _contact(detail, "STALE TEST 30s")
    _remarks(detail, "Row 11: sent once with a 30 s validity; must disappear without further messages.")
    return [event]


def row_delete(ctx: Ctx) -> list[ET.Element]:
    """Remove an object from the clients' maps instead of waiting for it to go stale."""
    event, detail = _event(ctx, str(uuid.uuid4()), "t-x-d-d", 0.0, 0.0, stale=20, how="h-g-i-g-o")
    ET.SubElement(detail, "link", {"uid": ctx.target, "relation": "none", "type": "none"})
    ET.SubElement(detail, "__forcedelete")
    return [event]


def row_dest(ctx: Ctx) -> list[ET.Element]:
    if not ctx.to:
        raise SystemExit("[x] --row dest needs --to CALLSIGN (the callsign of the receiving client)")
    pos = (HQ[0] - 0.02, HQ[1])
    event = _icon_marker(ctx, "VERIFY-DEST-LOGISTICS", pos, "mission_function.png",
                         "LOG: RESUPPLY DEGRADED", "Rail signalling down; workaround: road convoy via MSR 2.")
    marti = ET.SubElement(event.find("detail"), "marti")
    ET.SubElement(marti, "dest", {"callsign": ctx.to})
    return [event]


ROWS = {
    "unit": (row_unit, "1  Unit with native symbol"),
    "status": (row_status, "2  Status ring around the unit (+ long remarks, row 8)"),
    "asset": (row_asset, "3  Physical asset (proxy)"),
    "incident": (row_incident, "4  Incident marker with custom icon"),
    "ew-area": (row_ew_area, "5  EW effect area with fill"),
    "link": (row_link, "6  Dependency: <link> in unit + polyline"),
    "mf": (row_mf, "7  Mission-function markers (label with capability and TTMI)"),
    "mfcr": (row_mfcr, "9  MFCR summary marker"),
    "chat": (row_chat, "10 GeoChat notification"),
    "stale": (row_stale, "11 Expiry after 30 s (NFR5)"),
    "delete": (row_delete, "11b Explicit removal of an object (--uid, default VERIFY-STALE-TEST)"),
    "dest": (row_dest, "12 Directed delivery to one callsign (needs --to)"),
}
ALL = ["unit", "status", "asset", "incident", "ew-area", "link", "mf", "mfcr"]


def build_messages(row: str, ctx: Ctx) -> list[bytes]:
    names = ALL if row == "all" else [row]
    events = [e for name in names for e in ROWS[name][0](ctx)]
    return [ET.tostring(e, encoding="utf-8") for e in events]


async def send(config, messages: list[bytes]) -> None:
    import pytak

    class OneShot(pytak.QueueWorker):
        async def run(self, number_of_iterations: int = -1) -> None:
            await self.put_queue(messages[0])  # engine presence first (see presence())
            await asyncio.sleep(0.5)
            for message in messages[1:]:
                await self.put_queue(message)
            await asyncio.Event().wait()

    clitool = pytak.CLITool(config)
    await clitool.setup()
    clitool.add_tasks({OneShot(clitool.tx_queue, config)})
    cli_task = asyncio.create_task(clitool.run())
    await asyncio.sleep(0.5)
    if cli_task.done():
        cli_task.result()  # surfaces connection errors
    while not clitool.tx_queue.empty():
        await asyncio.sleep(0.1)
    await asyncio.sleep(1)
    for task in clitool.running_tasks:
        task.cancel()
    cli_task.cancel()
    await asyncio.gather(cli_task, *clitool.running_tasks, return_exceptions=True)


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--row", choices=[*ROWS, "all"])
    ap.add_argument("--list", action="store_true", help="list the rows and exit")
    ap.add_argument("--color", choices=list(COLOURS), default="amber", help="status ring colour")
    ap.add_argument("--to", help="receiving callsign for --row dest")
    ap.add_argument("--uid", default="VERIFY-STALE-TEST", help="object to remove with --row delete")
    ap.add_argument("--stale", type=int, default=600, help="validity of the test objects in seconds")
    ap.add_argument("--config", type=Path, default=DEFAULT_CONFIG)
    ap.add_argument("--dry-run", action="store_true", help="print the XML and exit")
    args = ap.parse_args()

    if args.list or not args.row:
        for name, (_, text) in ROWS.items():
            print(f"  {name:9} {text}")
        print(f"  {'all':9} rows {', '.join(ALL)}")
        return

    ctx = Ctx(dt.datetime.now(dt.timezone.utc), args.stale, args.color, args.to, args.uid)
    messages = [ET.tostring(presence(ctx), encoding="utf-8")] + build_messages(args.row, ctx)
    if args.dry_run:
        for m in messages:
            print(m.decode(), end="\n\n")
        return

    config = load_config(args.config)
    try:
        asyncio.run(send(config, messages))
    except (ConnectionRefusedError, OSError) as exc:
        print(f"[x] cannot reach {config['COT_URL']}: {exc}", file=sys.stderr)
        sys.exit(1)
    print(f"[+] row '{args.row}': {len(messages) - 1} CoT message(s) sent to {config['COT_URL']}")


if __name__ == "__main__":
    main()
