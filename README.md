# MDO Cyber Visualizer

Middleware for an engineering thesis: it fuses (simulated) cyber and EW incidents with a
cyber-physical dependency graph and broadcasts the result as Cursor on Target (CoT) to a
TAK server, so that commanders see the impact on their units in a standard TAK client.

```
Alert simulator -> Ingest -> Dependency engine (NetworkX) -> CoT translator (PyTAK) -> OpenTAKServer -> WinTAK-CIV
```

## Layout

| Path | Content |
|---|---|
| `engine/cot.py` | CoT event builder (XML) |
| `engine/hello_cot.py` | Phase 0 smoke test: sends demo markers to OTS |
| `engine/topology.py` | Loads and validates a topology YAML into a `networkx.DiGraph` |
| `engine/model.py` | Domain contracts: `Layer`, `Status`, `EffectType`, `Alert`, `Incident`, `StatusChange` |
| `engine/effects.py` | Effect taxonomy and direct-degradation rules |
| `engine/alerts.py` + `engine/schemas/alert.schema.json` | Alert format (JSON Schema) and parser |
| `engine/scenario.py` | Timeline loader: timed alerts + expected unit statuses |
| `engine/config.py` + `config/engine.yaml` | Thresholds, hysteresis, TACS weights, heartbeat, symbology |
| `engine/propagation.py` | Fusion engine: noisy-OR propagation, status with hysteresis, root causes, TACS ranking |
| `engine/indicators.py` | Mission-function indicators: capability, TTMI, restoration estimate, MFCR, data age |
| `engine/assess.py` | Offline run against the ground truth: `python -m engine.assess scenarios/demo_timeline.yaml` |
| `engine/ingest.py` | Validates raw alerts and correlates them into incidents (window, TTL, containment, resolution) |
| `engine/simulator.py` | Alert source interface and scenario replay with an operational clock |
| `engine/translator.py` | Maps state, incidents and indicators to CoT objects and GeoChat notifications |
| `engine/main.py` | Live pipeline: heartbeat, change-driven sending, reconnection |
| `engine/eventlog.py` | JSON Lines log of alerts, transitions and sent CoT messages (`logs/`) |
| `engine/verify_cot.py` | Sends single rows of the CoT mapping table to check them in WinTAK |
| `engine/validate.py` | `python -m engine.validate scenarios/demo_timeline.yaml` |
| `scenarios/` | Synthetic topologies and timelines |
| `iconset/` | Custom APP-6 style iconset (phase 4) |
| `config/config.example.ini` | Connection settings template (copy to `config.ini`) |
| `certs/` | Client certificates from OTS (git-ignored) |
| `docs/SETUP.md` | Environment setup: OpenTAKServer + WinTAK-CIV |

## Quick start (Windows, PowerShell)

```powershell
py -m venv .venv
.\.venv\Scripts\python -m pip install -r requirements.txt
Copy-Item config\config.example.ini config\config.ini
.\.venv\Scripts\python -m pytest -q
.\.venv\Scripts\python -m engine.hello_cot --dry-run
.\.venv\Scripts\python -m engine.hello_cot --count 1
```

## Run the scenario

```powershell
.\.venv\Scripts\python -m engine.main scenarios/demo_timeline.yaml                  # live, Ctrl+C to stop
.\.venv\Scripts\python -m engine.main scenarios/demo_timeline.yaml --hold-at 75     # freeze the picture at t = 75 s
.\.venv\Scripts\python -m engine.main scenarios/demo_timeline.yaml --dry-run --hold-at 75   # print the CoT only
```

See [docs/SETUP.md](docs/SETUP.md) for the server and client setup.
