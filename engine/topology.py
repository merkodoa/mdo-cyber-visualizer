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
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import networkx as nx
import yaml

from engine.model import Layer

VALID_LAYERS = {layer.value for layer in Layer}
GEO_ALLOWED = {Layer.UNIT.value, Layer.EQUIPMENT.value}


class TopologyError(ValueError):
    pass


def _check_geo(node_id: str, geo: Any) -> None:
    if not isinstance(geo, dict) or "lat" not in geo or "lon" not in geo:
        raise TopologyError(f"node {node_id}: geo must be a mapping with lat and lon")
    if not (-90 <= float(geo["lat"]) <= 90 and -180 <= float(geo["lon"]) <= 180):
        raise TopologyError(f"node {node_id}: geo out of range {geo}")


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
    return node_id, attrs


def build_topology(data: dict[str, Any], name: str = "topology") -> nx.DiGraph:
    g = nx.DiGraph(name=data.get("scenario", {}).get("name", name))

    for node in data.get("nodes", []):
        node_id, attrs = _validate_node(node)
        if node_id in g:
            raise TopologyError(f"duplicate node id {node_id!r}")
        g.add_node(node_id, **attrs)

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
    return g


def load_topology(path: str | Path) -> nx.DiGraph:
    path = Path(path)
    data = yaml.safe_load(path.read_text(encoding="utf-8"))
    return build_topology(data, name=path.stem)


def impacted_units(g: nx.DiGraph, compromised: str) -> list[str]:
    """Geolocated units reachable from a compromised node (no scoring yet)."""
    return sorted(n for n in nx.descendants(g, compromised) if g.nodes[n]["layer"] == Layer.UNIT.value)
