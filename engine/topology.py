"""Load a scenario topology (YAML) into a NetworkX dependency graph.

Edge direction: dependency -> dependent (b -> a when "a depends_on b"),
so that degradation propagates along edge direction (descendants = impacted).
"""

from __future__ import annotations

from pathlib import Path

import networkx as nx
import yaml

VALID_LAYERS = {"equipment", "service", "information", "task", "mission", "unit"}


def load_topology(path: str | Path) -> nx.DiGraph:
    data = yaml.safe_load(Path(path).read_text(encoding="utf-8"))
    g = nx.DiGraph(name=data.get("scenario", {}).get("name", Path(path).stem))

    for node in data["nodes"]:
        attrs = dict(node)
        node_id = attrs.pop("id")
        if attrs.get("layer") not in VALID_LAYERS:
            raise ValueError(f"node {node_id}: invalid layer {attrs.get('layer')!r}")
        g.add_node(node_id, **attrs)

    for edge in data["edges"]:
        dependent, dependency = edge["from"], edge["depends_on"]
        for n in (dependent, dependency):
            if n not in g:
                raise ValueError(f"edge references unknown node {n!r}")
        weight = float(edge.get("weight", 1.0))
        if not 0.0 <= weight <= 1.0:
            raise ValueError(f"edge {dependent}->{dependency}: weight {weight} outside [0, 1]")
        g.add_edge(dependency, dependent, weight=weight)

    if not nx.is_directed_acyclic_graph(g):
        raise ValueError(f"dependency cycle detected: {nx.find_cycle(g)}")
    return g


def impacted_units(g: nx.DiGraph, compromised: str) -> list[str]:
    """Geolocated units reachable from a compromised node (no scoring yet)."""
    return sorted(n for n in nx.descendants(g, compromised) if g.nodes[n]["layer"] == "unit")
