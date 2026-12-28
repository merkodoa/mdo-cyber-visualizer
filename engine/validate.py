"""Validate a scenario (topology + timeline) and the engine config, print a summary.

Usage:
    python -m engine.validate scenarios/demo_timeline.yaml
    python -m engine.validate scenarios/demo_timeline.yaml --config config/engine.yaml
"""

from __future__ import annotations

import argparse
import sys
from collections import Counter
from pathlib import Path

import networkx as nx

from engine.config import DEFAULT_PATH, load_config
from engine.model import Layer
from engine.scenario import load_scenario
from engine.topology import mission_functions


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("timeline", type=Path)
    ap.add_argument("--config", type=Path, default=DEFAULT_PATH)
    args = ap.parse_args(argv)

    try:
        cfg = load_config(args.config)
        sc = load_scenario(args.timeline)
    except Exception as exc:  # report any validation problem in one line
        print(f"[x] INVALID: {exc}", file=sys.stderr)
        return 1

    g = sc.topology
    layers = Counter(data["layer"] for _, data in g.nodes(data=True))
    effects = Counter(a.alert.effect.value for a in sc.alerts)
    units = [n for n, d in g.nodes(data=True) if d["layer"] == Layer.UNIT.value]
    alternatives = g.graph["alternatives"]
    supporting = {n for a in alternatives for n, _ in a.depends_on}
    uncovered = [f.id for f in mission_functions(g) if not any(f.id in a.provides for a in alternatives)]
    unreachable = [n for n, d in g.nodes(data=True)
                   if d["layer"] == Layer.EQUIPMENT.value and n not in supporting
                   and not any(g.nodes[x]["layer"] == Layer.UNIT.value for x in nx.descendants(g, n))]

    print(f"[+] scenario   : {sc.name}")
    print(f"[+] topology   : {g.number_of_nodes()} nodes, {g.number_of_edges()} edges")
    for layer in Layer:
        print(f"      {layer.value:<12} {layers.get(layer.value, 0)}")
    print(f"[+] units      : {', '.join(units)}")
    print(f"[+] alternatives: {len(alternatives)}")
    print(f"[+] alerts     : {len(sc.alerts)} over {sc.duration:.0f} s")
    for effect, n in effects.most_common():
        print(f"      {effect:<20} {n}")
    print(f"[+] checkpoints: {len(sc.expected)}")
    print(f"[+] config     : amber>={cfg.threshold_amber}, red>={cfg.threshold_red}, "
          f"hysteresis={cfg.hysteresis}, heartbeat={cfg.heartbeat_s:.0f}s, stale={cfg.stale_s:.0f}s")
    if unreachable:
        print(f"[!] equipment with no dependent unit (never visible to the commander): {', '.join(unreachable)}")
    if uncovered:
        print(f"[!] mission functions without any alternative: {', '.join(uncovered)}")
    print("[+] OK")
    return 0


if __name__ == "__main__":
    sys.exit(main())
