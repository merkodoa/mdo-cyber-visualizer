"""Load and validate a scenario topology (YAML) into a NetworkX dependency graph.

Edge direction: dependency -> dependent (u -> v when "v depends_on u"),
so that degradation propagates along edge direction (descendants = impacted).

Node attributes (see scenarios/demo_topology.yaml):
  layer     required, one of engine.model.Layer
  label     required, human-readable name
  kind      optional, free text (satellite, scada, ...)
  geo       {lat, lon} - required for units, optional for equipment, forbidden otherwise
  cot_type  required for units (e.g. a-f-G-U-C-I)
  severity  TSAS_t in [0, 1] - tasks only (default 0.5)
  cvss      max CVSS score in [0, 10] - equipment only, used for VBS_a (optional)
  (scenario.hq {lat, lon}, optional, is the position of the mission-function view)
  mission_function  marks a service, information or task node as a mission function:
            {id, name, min_capability, domain} and either
            continuous: true or decision_points: [{label, start_min, end_min}],
            in minutes after H-hour (end_min defaults to start_min)

``alternatives`` lists means that can replace mission functions:
  id, label  required
  provides   {mission function id: share of the function in (0, 1]}
  ready_min  preparation time in minutes (>= 0)
  depends_on [{node, weight}] - graph nodes whose degradation weakens the alternative (optional)
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import networkx as nx
import yaml

from engine.model import Alternative, DecisionPoint, Layer, MissionFunction

VALID_LAYERS = {layer.value for layer in Layer}
GEO_ALLOWED = {Layer.UNIT.value, Layer.EQUIPMENT.value}
FUNCTION_LAYERS = {Layer.SERVICE.value, Layer.INFORMATION.value, Layer.TASK.value}


class TopologyError(ValueError):
    pass


def _check_geo(node_id: str, geo: Any) -> None:
    if not isinstance(geo, dict) or "lat" not in geo or "lon" not in geo:
        raise TopologyError(f"node {node_id}: geo must be a mapping with lat and lon")
    if not (-90 <= float(geo["lat"]) <= 90 and -180 <= float(geo["lon"]) <= 180):
        raise TopologyError(f"node {node_id}: geo out of range {geo}")


def _parse_function(node_id: str, layer: str, raw: Any) -> MissionFunction:
    where = f"node {node_id}: mission_function"
    if layer not in FUNCTION_LAYERS:
        raise TopologyError(f"{where} is only valid for service, information and task nodes")
    if not isinstance(raw, dict):
        raise TopologyError(f"{where} must be a mapping")
    unknown = set(raw) - {"id", "name", "min_capability", "domain", "continuous", "decision_points"}
    if unknown:
        raise TopologyError(f"{where}: unknown fields {sorted(unknown)}")
    for key in ("id", "name", "min_capability", "domain"):
        if raw.get(key) in (None, ""):
            raise TopologyError(f"{where}: missing {key}")
    c_min = float(raw["min_capability"])
    if not 0.0 < c_min <= 1.0:
        raise TopologyError(f"{where}: min_capability {c_min} outside (0, 1]")

    points = []
    for p in raw.get("decision_points") or []:
        if not p.get("label") or "start_min" not in p:
            raise TopologyError(f"{where}: a decision point needs label and start_min")
        start = float(p["start_min"])
        end = float(p.get("end_min", start))
        if end < start:
            raise TopologyError(f"{where}: decision point {p['label']!r} ends before it starts")
        points.append(DecisionPoint(p["label"], start, end))
    continuous = raw.get("continuous", False) is True
    if continuous == bool(points):
        raise TopologyError(f"{where}: give either continuous: true or decision_points")
    return MissionFunction(
        id=raw["id"], name=raw["name"], node_id=node_id, min_capability=c_min, domain=raw["domain"],
        decision_points=tuple(sorted(points, key=lambda p: p.start_min)),
        continuous=continuous,
    )


def _parse_alternatives(g: nx.DiGraph, raw: Any) -> tuple[Alternative, ...]:
    functions = {f.id: f for f in mission_functions(g)}
    found: dict[str, Alternative] = {}
    for entry in raw or []:
        if not isinstance(entry, dict) or not entry.get("id") or not entry.get("label"):
            raise TopologyError(f"alternative without id or label: {entry}")
        where = f"alternative {entry['id']}"
        unknown = set(entry) - {"id", "label", "provides", "ready_min", "depends_on"}
        if unknown:
            raise TopologyError(f"{where}: unknown fields {sorted(unknown)}")
        if entry["id"] in found:
            raise TopologyError(f"duplicate alternative id {entry['id']!r}")
        if not isinstance(entry.get("provides"), dict) or not entry["provides"]:
            raise TopologyError(f"{where}: provides must map mission functions to their share")
        provides = {f: float(share) for f, share in entry["provides"].items()}
        for f, share in provides.items():
            if f not in functions:
                raise TopologyError(f"{where}: unknown mission function {f!r}")
            if not 0.0 < share <= 1.0:
                raise TopologyError(f"{where}: share {share} of {f} outside (0, 1]")
        if "ready_min" not in entry or float(entry["ready_min"]) < 0:
            raise TopologyError(f"{where}: ready_min must be given and >= 0")

        depends_on: dict[str, float] = {}
        for d in entry.get("depends_on") or []:
            node, weight = d.get("node"), float(d.get("weight", 1.0))
            if node not in g:
                raise TopologyError(f"{where}: depends on unknown node {node!r}")
            if node in depends_on:
                raise TopologyError(f"{where}: duplicate dependency {node}")
            if not 0.0 <= weight <= 1.0:
                raise TopologyError(f"{where}: weight {weight} outside [0, 1]")
            for f in provides:
                if node == functions[f].node_id or node in nx.descendants(g, functions[f].node_id):
                    raise TopologyError(f"{where}: depends on {node}, which relies on {f} that it should replace")
            depends_on[node] = weight
        found[entry["id"]] = Alternative(entry["id"], entry["label"], provides, float(entry["ready_min"]),
                                         tuple(depends_on.items()))
    return tuple(found.values())


def _validate_node(node: dict[str, Any]) -> tuple[str, dict[str, Any]]:
    attrs = dict(node)
    node_id = attrs.pop("id", None)
    if not node_id:
        raise TopologyError(f"node without id: {node}")
    layer = attrs.get("layer")
    if layer not in VALID_LAYERS:
        raise TopologyError(f"node {node_id}: invalid layer {layer!r}")
    if not attrs.get("label"):
        raise TopologyError(f"node {node_id}: missing label")

    geo = attrs.get("geo")
    if geo is not None:
        if layer not in GEO_ALLOWED:
            raise TopologyError(f"node {node_id}: layer {layer} cannot be geolocated")
        _check_geo(node_id, geo)

    if layer == Layer.UNIT.value:
        if geo is None:
            raise TopologyError(f"unit {node_id}: geo is required")
        if not str(attrs.get("cot_type", "")).startswith("a-"):
            raise TopologyError(f"unit {node_id}: cot_type (e.g. a-f-G-U-C-I) is required")

    if layer == Layer.TASK.value:
        severity = float(attrs.setdefault("severity", 0.5))
        if not 0.0 <= severity <= 1.0:
            raise TopologyError(f"task {node_id}: severity {severity} outside [0, 1]")
    elif "severity" in attrs:
        raise TopologyError(f"node {node_id}: severity is only valid for tasks")

    if "cvss" in attrs:
        if layer != Layer.EQUIPMENT.value:
            raise TopologyError(f"node {node_id}: cvss is only valid for equipment")
        if not 0.0 <= float(attrs["cvss"]) <= 10.0:
            raise TopologyError(f"node {node_id}: cvss {attrs['cvss']} outside [0, 10]")

    if "mission_function" in attrs:
        attrs["mission_function"] = _parse_function(node_id, layer, attrs["mission_function"])
    return node_id, attrs


def build_topology(data: dict[str, Any], name: str = "topology") -> nx.DiGraph:
    scenario = data.get("scenario", {})
    g = nx.DiGraph(name=scenario.get("name", name))
    if scenario.get("hq") is not None:
        _check_geo("scenario.hq", scenario["hq"])
        g.graph["hq"] = scenario["hq"]

    for node in data.get("nodes", []):
        node_id, attrs = _validate_node(node)
        if node_id in g:
            raise TopologyError(f"duplicate node id {node_id!r}")
        g.add_node(node_id, **attrs)

    ids = [f.id for f in mission_functions(g)]
    if len(ids) != len(set(ids)):
        raise TopologyError(f"duplicate mission function id in {sorted(ids)}")

    for edge in data.get("edges", []):
        dependent, dependency = edge.get("from"), edge.get("depends_on")
        for n in (dependent, dependency):
            if n not in g:
                raise TopologyError(f"edge references unknown node {n!r}")
        if dependent == dependency:
            raise TopologyError(f"node {dependent} cannot depend on itself")
        if g.has_edge(dependency, dependent):
            raise TopologyError(f"duplicate edge {dependent} -> {dependency}")
        weight = float(edge.get("weight", 1.0))
        if not 0.0 <= weight <= 1.0:
            raise TopologyError(f"edge {dependent}->{dependency}: weight {weight} outside [0, 1]")
        g.add_edge(dependency, dependent, weight=weight)

    if not nx.is_directed_acyclic_graph(g):
        raise TopologyError(f"dependency cycle detected: {nx.find_cycle(g)}")
    g.graph["alternatives"] = _parse_alternatives(g, data.get("alternatives"))
    return g


def load_topology(path: str | Path) -> nx.DiGraph:
    path = Path(path)
    data = yaml.safe_load(path.read_text(encoding="utf-8"))
    return build_topology(data, name=path.stem)


def mission_functions(g: nx.DiGraph) -> list[MissionFunction]:
    """Mission functions defined in the topology, ordered by id."""
    found = [d["mission_function"] for _, d in g.nodes(data=True) if "mission_function" in d]
    return sorted(found, key=lambda f: f.id)


def impacted_units(g: nx.DiGraph, compromised: str) -> list[str]:
    """Geolocated units reachable from a compromised node (no scoring yet)."""
    return sorted(n for n in nx.descendants(g, compromised) if g.nodes[n]["layer"] == Layer.UNIT.value)
