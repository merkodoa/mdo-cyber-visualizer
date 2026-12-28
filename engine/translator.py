"""Translate the engine state into Cursor on Target objects (thesis Table cot-mapping).

The translator describes *what* should be on the map as a dictionary of ``CotObject``
by uid. Objects are immutable and carry no transmission time, so a comparison with
the previous picture shows what changed and has to be sent (see Pipeline in engine/main.py).
"""

from __future__ import annotations

import datetime as dt
import math
import xml.etree.ElementTree as ET
from collections.abc import Collection, Mapping
from dataclasses import dataclass

import networkx as nx

from engine.config import EngineConfig, rgb_to_cot_argb
from engine.cot import add_circle, add_line, new_event
from engine.effects import EFFECTS, direct_degradation
from engine.iconset import ICON_TYPE, iconset_path, suspected
from engine.indicators import FunctionIndicators, MissionPicture
from engine.model import AlertState, Incident, Layer, Status
from engine.propagation import FusionState
from engine.recommend import Option, Recommendation, Verdict

Position = tuple[float, float]

STATUS_TEXT = {Status.GREEN: "FULLY CAPABLE", Status.AMBER: "DEGRADED", Status.RED: "NON-OPERATIONAL"}
LINE_COLOUR = rgb_to_cot_argb("#FFFF00")
# Distances in degrees; icons and labels stay apart down to a map scale of about 2 km per 130 px.
ROW_DEG = 0.0095  # spacing of the mission-function column and of stacked incident markers
INCIDENT_DEG = 0.0115  # first incident marker above its asset
COLUMN_DEG = 0.055  # distance of the column from the headquarters


@dataclass(frozen=True)
class CotObject:
    uid: str
    kind: str  # unit, status, asset, incident, ew_area, link, function, mfcr or domain
    cot_type: str
    position: Position
    callsign: str
    remarks: str
    icon: str | None = None
    radius_m: float | None = None
    stroke: int = 0
    fill: int = 0
    weight: float = 4.0
    hae: float = 0.0  # drawings only, see new_event
    path: tuple[Position, ...] = ()
    related: tuple[tuple[str, str], ...] = ()  # (uid, type) of linked objects
    dest: tuple[str, ...] = ()  # receiving callsigns; empty = everyone

    def to_xml(self, now: dt.datetime, stale_s: float) -> bytes:
        event, detail = new_event(self.uid, self.cot_type, *self.position, now, stale_s, hae=self.hae)
        if self.icon:
            ET.SubElement(detail, "usericon", {"iconsetpath": iconset_path(self.icon)})
        if self.radius_m is not None:
            add_circle(detail, self.uid, self.radius_m, self.stroke, self.fill, self.weight)
        if self.path:
            add_line(detail, self.path, self.hae, self.stroke, self.weight)
        ET.SubElement(detail, "contact", {"callsign": self.callsign})
        if self.radius_m is not None or self.path:
            ET.SubElement(detail, "labels_on", {"value": "false" if self.path else "true"})
        for uid, cot_type in self.related:
            ET.SubElement(detail, "link", {"uid": uid, "type": cot_type, "relation": "p-p"})
        ET.SubElement(detail, "remarks").text = self.remarks
        if self.dest:
            marti = ET.SubElement(detail, "marti")
            for callsign in self.dest:
                ET.SubElement(marti, "dest", {"callsign": callsign})
        return ET.tostring(event, encoding="utf-8")


def percent(x: float) -> int:
    """Rounded down, so that a value below its minimum is never shown as equal to it."""
    return math.floor(x * 100 + 1e-6)


class Translator:
    def __init__(self, g: nx.DiGraph, cfg: EngineConfig, h_hour: dt.datetime, tz: dt.tzinfo = dt.timezone.utc):
        self.g, self.cfg, self.h_hour, self.tz = g, cfg, h_hour, tz
        self.units = [n for n, a in g.nodes(data=True) if a["layer"] == Layer.UNIT.value]
        self._upstream = {u: nx.ancestors(g, u) for u in self.units}
        self.drawing_hae = float(cfg.symbology["drawing_hae_m"])
        self._observed: dict[str, dt.datetime] = {}
        hq = g.graph.get("hq") or (g.nodes[self.units[0]]["geo"] if self.units else {"lat": 0.0, "lon": 0.0})
        self.hq: Position = (float(hq["lat"]), float(hq["lon"]))

    # --- helpers -----------------------------------------------------------

    def _position(self, node: str) -> Position | None:
        geo = self.g.nodes[node].get("geo")
        return (float(geo["lat"]), float(geo["lon"])) if geo else None

    def proxy(self, asset: str) -> str | None:
        """Node at whose position an asset is shown: itself, or the nearest dependent equipment or unit."""
        dependants = [n for layer in nx.bfs_layers(self.g, asset) for n in layer if self._position(n)]
        equipment = [n for n in dependants if self.g.nodes[n]["layer"] == Layer.EQUIPMENT.value]
        return next(iter(equipment or dependants), None)

    def _time(self, t: dt.datetime | None) -> str:
        """Time of day; a later day than H-hour is marked, e.g. 13:30 +1d for a 24 h estimate."""
        if t is None:
            return "-"
        local = t.astimezone(self.tz)
        days = (local.date() - self.h_hour.astimezone(self.tz).date()).days
        return f"{local:%H:%M}" + (f" +{days}d" if days > 0 else "")

    def _as_of(self, t: dt.datetime | None) -> str:
        return f"As of {self._time(t)}." if t else "No incident reported."

    def _displayed(self, i: Incident) -> bool:
        """Incidents that at least degrade their own target; weaker ones are only logged."""
        return direct_degradation(i.effect, i.severity, i.confidence) >= self.cfg.threshold_amber - 1e-9

    def _confirmed(self, i: Incident) -> bool:
        """Incidents below this confidence get the dashed icon and are called suspected (FR9)."""
        return i.confidence >= float(self.cfg.symbology["confirmed_confidence"]) - 1e-9

    def _cause(self, assets, incidents: list[Incident]) -> str:
        texts = [f"{'' if self._confirmed(i) else 'suspected '}{EFFECTS[i.effect].label} on "
                 f"{self.g.nodes[i.asset]['label']} ({i.asset})" for i in incidents if i.asset in assets]
        return f"Cause: {'; '.join(texts)}." if texts else ""

    def _need(self, r: FunctionIndicators, now: dt.datetime) -> str:
        """When the function is needed and how long that is from now."""
        if r.function.continuous:
            return "Needed continuously" + (", impact is immediate." if r.below else ".")
        p = r.decision_point
        if p is None:
            return "No further decision point."
        start = self.h_hour + dt.timedelta(minutes=p.start_min)
        text = f"Needed for {p.label} at {self._time(start)}"
        if p.end_min > p.start_min:
            text += f"-{self._time(self.h_hour + dt.timedelta(minutes=p.end_min))}"
        return text + (f", impact {self._impact(r)}." if r.below else ".")

    @staticmethod
    def _minutes(r: FunctionIndicators) -> int:
        return math.ceil(r.ttmi.total_seconds() / 60 - 1e-6)

    def _impact(self, r: FunctionIndicators) -> str:
        return f"in {self._minutes(r)} min" if self._minutes(r) > 0 else "now"

    def _restoration(self, r: FunctionIndicators) -> str:
        if r.restoration_at is None:
            return ""
        when = ""
        if r.ttmi is not None and not r.function.continuous:  # below the minimum and needed later
            when = " (after it is needed)" if r.late else " (before it is needed)"
        return f"Restoration est. {self._time(r.restoration_at)}{when}."

    def _advice(self, rec: Recommendation | None) -> str:
        """The recommended alternative with what the commander needs to order it."""
        if rec is None:
            return ""
        o = rec.best
        if o is None:
            late = next((x for x in rec.others if x.verdict is Verdict.LATE), None)
            return "No alternative is ready in time." if late else "No usable alternative."
        when = f", start by {self._time(o.start_by)}" if o.start_by else ""
        if o.verdict is Verdict.DELAYED:
            when = f", at {self._time(o.ready_at)}, after the window opens"
        text = f"{o.alternative.label} ({percent(o.capability)}%, ready in {o.alternative.ready_min:g} min{when})."
        if o.verdict is Verdict.PARTIAL:
            return f"No alternative reaches the minimum; best partial: {text}"
        return f"{'If not restored in time' if rec.fallback else 'Recommended'}: {text}"

    def _advice_short(self, rec: Recommendation | None) -> str:
        if rec is None:
            return ""
        if rec.best is None:
            return "no usable alternative"
        kind = ("partial alternative" if rec.best.verdict is Verdict.PARTIAL
                else "reserve" if rec.fallback else "recommended")
        return f"{kind}: {rec.best.alternative.label}"

    def _rejected(self, rec: Recommendation | None) -> str:
        """Alternatives that do not help now, with the reason (contains technical causes)."""
        def reason(o: Option) -> str:
            if o.verdict is Verdict.LATE:
                return f"ready only at {self._time(o.ready_at)}"
            if o.verdict is Verdict.AFFECTED or (o.verdict is Verdict.PARTIAL and o.causes):
                return (f"{percent(o.capability)}%, affected by the attack on "
                        f"{', '.join(self.g.nodes[c]['label'] for c in o.causes)}")
            return f"{percent(o.capability)}% only"

        rejected = [o for o in rec.others if o.verdict not in (Verdict.ADEQUATE, Verdict.DELAYED)] if rec else []
        return (f"Rejected: {'; '.join(f'{o.alternative.label} ({reason(o)})' for o in rejected)}."
                if rejected else "")

    # --- objects -----------------------------------------------------------

    def translate(self, state: FusionState, picture: MissionPicture,
                  advice: Mapping[str, Recommendation] | None = None) -> dict[str, CotObject]:
        advice = advice or {}
        shown = [i for i in state.incidents if self._displayed(i)]
        objects = [*self._unit_objects(state, picture, shown, advice), *self._incident_objects(state, shown),
                   *self._function_objects(state, picture, shown, advice)]
        return {o.uid: o for o in objects}

    def _unit_objects(self, state: FusionState, picture: MissionPicture, shown: list[Incident],
                      advice: Mapping[str, Recommendation]):
        ring = self.cfg.symbology["status_ring"]
        for u in self.units:
            attrs, status, causes = self.g.nodes[u], state.statuses[u], state.causes[u]
            pos = self._position(u)
            seen = [i.last_seen for i in state.incidents if i.asset in causes]
            if seen:
                self._observed[u] = max([*seen, self._observed.get(u, seen[0])])
            below = [r for r in picture.functions if r.below and r.function.node_id in self._upstream[u]]
            parts = [" ".join(p for p in (
                f"{r.function.name} ({r.function.id}) {percent(r.capability)}% "
                f"(min. {percent(r.function.min_capability)}%).", self._need(r, state.at), self._restoration(r),
                self._advice(advice.get(r.function.id))) if p) for r in below]
            parts = parts or ["All supporting mission functions are at or above their minimum."]
            parts += [self._as_of(self._observed.get(u)), self._cause(causes, shown)]
            yield CotObject(u, "unit", attrs["cot_type"], pos, attrs["label"],
                            f"{attrs['label']}. Operational status: see the ring around the unit.")
            yield CotObject(f"{u}.status", "status", ring["cot_type"], pos,
                            f"{attrs['label']} - {STATUS_TEXT[status]}", " ".join(p for p in parts if p),
                            radius_m=float(ring["radius_m"]), stroke=self.cfg.status_argb(status),
                            weight=float(ring["stroke_weight"]), related=((u, attrs["cot_type"]),), hae=self.drawing_hae)

    def _incident_objects(self, state: FusionState, shown: list[Incident]):
        unit_positions = {self._position(u) for u in self.units}
        stacked: dict[str, int] = {}
        for i in shown:
            proxy, effect = self.proxy(i.asset), EFFECTS[i.effect].label
            uid = f"{i.asset}.{i.effect.value}"
            if i.geo and i.geo.radius_m > 0:
                area = self.cfg.symbology["ew_area"]
                yield CotObject(f"{uid}.area", "ew_area", area["cot_type"], (i.geo.lat, i.geo.lon),
                                f"{effect.upper()} AREA", f"Estimated area of {effect}. {self._as_of(i.last_seen)}",
                                radius_m=i.geo.radius_m, stroke=self.cfg.status_argb(Status.RED),
                                fill=self.cfg.status_argb(Status.RED, float(area["fill_alpha"])),
                                hae=self.drawing_hae)
            if proxy is None:
                continue
            pos, label = self._position(proxy), self.g.nodes[proxy]["label"]
            # Equipment carried by a unit has the same position; its symbol would hide the unit.
            if self.g.nodes[proxy]["layer"] == Layer.EQUIPMENT.value and pos not in unit_positions:
                yield CotObject(proxy, "asset", "a-f-G-I", pos, label,
                                f"Supports: {', '.join(self.g.nodes[u]['label'] for u in self._dependent_units(proxy))}.")
            row = stacked[proxy] = stacked.get(proxy, 0) + 1
            confirmed = self._confirmed(i)
            icon = self.cfg.effect_icons[i.effect]
            phase = "Contained, not yet restored. " if i.state is AlertState.CONTAINED else ""
            technique = f" Technique {i.technique}." if i.technique else ""
            yield CotObject(uid, "incident", ICON_TYPE, (pos[0] + INCIDENT_DEG + (row - 1) * ROW_DEG, pos[1]),
                            effect.upper(),
                            f"{'Confirmed' if confirmed else 'Suspected'}: {effect} on "
                            f"{self.g.nodes[i.asset]['label']} ({i.asset}). {phase}"
                            f"Severity {i.severity:g}, confidence {i.confidence:g}.{technique} "
                            f"Since {self._time(i.first_seen)}. {self._as_of(i.last_seen)}",
                            icon=icon if confirmed else suspected(icon))
            for u in self._dependent_units(i.asset):
                if state.statuses[u] is Status.GREEN or i.asset not in state.causes[u] or self._position(u) == pos:
                    continue
                path = (pos, self._position(u))
                yield CotObject(f"{proxy}.{u}.link", "link", "u-d-f", pos, f"{label} -> {self.g.nodes[u]['label']}",
                                f"{self.g.nodes[u]['label']} is affected through {label}.",
                                stroke=LINE_COLOUR, weight=3.0, path=path,
                                hae=self.drawing_hae)

    def _dependent_units(self, node: str) -> list[str]:
        return [u for u in self.units if node in self._upstream[u]]

    def _function_objects(self, state: FusionState, picture: MissionPicture, shown: list[Incident],
                          advice: Mapping[str, Recommendation]):
        lat, lon = self.hq[0], self.hq[1] + COLUMN_DEG
        observed = [r.observed_at for r in picture.functions if r.observed_at]
        if picture.functions:
            yield CotObject("MFCR", "mfcr", ICON_TYPE, (lat + ROW_DEG, lon),
                            f"MFCR {picture.met}/{len(picture.functions)}",
                            f"Mission function continuity rate: {picture.met} of {len(picture.functions)} functions at or "
                            f"above their minimum. {self._as_of(max(observed, default=None))}", icon="mfcr.png")
        for row, r in enumerate(picture.functions):
            f = r.function
            pos = (lat - row * ROW_DEG, lon)
            label = f"{f.id} {f.name} {percent(r.capability)}/{percent(f.min_capability)}%"
            if r.ttmi is not None:
                label += f" TTMI {self._minutes(r)}m" + ("!" if r.late else "")
            rec = advice.get(f.id)
            as_of = self._as_of(r.observed_at)
            yield CotObject(f.id, "function", ICON_TYPE, pos, label, " ".join(p for p in (
                f"{self.g.nodes[f.node_id]['label']}. Capability {percent(r.capability)}% "
                f"(min. {percent(f.min_capability)}%).",
                self._need(r, state.at), self._restoration(r), self._advice(rec), as_of,
                self._cause(r.causes, shown), self._rejected(rec)) if p), icon="mission_function.png")
            # FR17: the responsible domain sees only its own capability, without the technical cause.
            receivers = self.cfg.domain_callsigns.get(f.domain, ())
            if receivers:
                yield CotObject(f"{f.id}.{f.domain}", "domain", ICON_TYPE, pos,
                                f"{f.name} {'DEGRADED' if r.below else 'AVAILABLE'}",
                                " ".join(p for p in (self._need(r, state.at), self._restoration(r), self._advice(rec),
                                                     as_of) if p), icon="mission_function.png", dest=receivers)

    # --- notification ------------------------------------------------------

    def notification(self, state: FusionState, picture: MissionPicture,
                     advice: Mapping[str, Recommendation] | None = None,
                     changed: Collection[str] = ()) -> str | None:
        """GeoChat text for a significant change, or None.

        Significant: a mission function crossed its minimum, or a unit that supports one
        of the N most critical affected tasks got worse, or the recommended alternative of a
        function is no longer the best one (``changed``). Other changes update the map only.
        """
        advice = advice or {}
        n = self.cfg.priority_notify_top
        top_tasks = {p.task for p in state.priorities[:n]}
        worse = [c for c in state.changes if c.node_id in self._upstream and c.new.rank > c.old.rank
                 and top_tasks & self._upstream[c.node_id]]
        if n < 1 or not (picture.crossed or worse or changed):
            return None
        parts = [f"{self.g.nodes[c.node_id]['label']} {STATUS_TEXT[c.new].lower()}" for c in worse]
        below = [r for r in picture.functions if r.below]
        if not below:
            parts.append("All mission functions at or above threshold")
        else:
            parts.append(f"{len(below)} of {len(picture.functions)} mission functions below threshold")
            crossed = [r for r in below if r.function.id in picture.crossed or r.function.id in changed]
            for r in crossed + [r for r in below[:n] if r not in crossed]:
                text = f"{r.function.id} {r.function.name}: "
                text += f"impact {self._impact(r)}" if r.ttmi is not None else "no further decision point"
                if r.restoration_at:
                    text += f", restoration est. {self._time(r.restoration_at)}"
                short = self._advice_short(advice.get(r.function.id))
                if short:
                    text += f", {'now ' if r.function.id in changed else ''}{short}"
                parts.append(text)
        return "; ".join(parts)
