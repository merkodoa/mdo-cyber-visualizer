"""Phase 0 smoke test: push a few CoT markers to OpenTAKServer with PyTAK.

Usage:
    python -m engine.hello_cot                 # send every SEND_INTERVAL s until Ctrl+C
    python -m engine.hello_cot --count 1       # send once and exit
    python -m engine.hello_cot --dry-run       # print the XML, do not connect
"""

from __future__ import annotations

import argparse
import asyncio
import configparser
import sys
from pathlib import Path

from engine.cot import CotEvent

ROOT = Path(__file__).resolve().parent.parent
DEFAULT_CONFIG = ROOT / "config" / "config.ini"
EXAMPLE_CONFIG = ROOT / "config" / "config.example.ini"

# A small demo picture around Warsaw: one friendly unit, the SATCOM ground
# station it depends on, and a hostile unit. Symbols are rendered by WinTAK
# from the CoT type (MIL-STD-2525 hierarchy).
def demo_events(stale_seconds: int) -> list[CotEvent]:
    return [
        CotEvent(
            uid="MDO-DEMO-SATCOM-GS-01",
            cot_type="a-f-G-I",  # friendly ground installation
            lat=52.2530,
            lon=20.8990,
            callsign="SATCOM GS-01",
            stale_seconds=stale_seconds,
            remarks="Phase 0 demo: SATCOM ground station (status: GREEN)",
        ),
        CotEvent(
            uid="MDO-DEMO-1-INF-COY",
            cot_type="a-f-G-U-C-I",  # friendly ground infantry
            lat=52.2297,
            lon=21.0122,
            callsign="1 INF COY",
            stale_seconds=stale_seconds,
            remarks="Phase 0 demo: depends on SATCOM GS-01 for C2 link",
            links=[("MDO-DEMO-SATCOM-GS-01", "a-f-G-I", "p-p")],
        ),
        CotEvent(
            uid="MDO-DEMO-HOSTILE-ARMOR",
            cot_type="a-h-G-U-C-A",  # hostile ground armour
            lat=52.1900,
            lon=21.1500,
            callsign="HOSTILE ARMOR",
            stale_seconds=stale_seconds,
            remarks="Phase 0 demo: hostile track",
        ),
    ]


def load_config(path: Path) -> configparser.SectionProxy:
    parser = configparser.ConfigParser()
    if not path.exists():
        print(f"[!] {path} not found, falling back to {EXAMPLE_CONFIG.name}", file=sys.stderr)
        path = EXAMPLE_CONFIG
    parser.read(path, encoding="utf-8")
    section = parser["mdo"]
    # Resolve relative cert paths against the repo root.
    for key in ("PYTAK_TLS_CLIENT_CERT", "PYTAK_TLS_CLIENT_KEY", "PYTAK_TLS_CLIENT_CAFILE"):
        if key in section and not Path(section[key]).is_absolute():
            section[key] = str(ROOT / section[key])
    return section


async def run(config: configparser.SectionProxy, count: int) -> None:
    import pytak  # imported lazily so --dry-run works without the package

    interval = config.getint("SEND_INTERVAL", fallback=10)
    finished = asyncio.Event()

    class DemoSender(pytak.QueueWorker):
        async def run(self, number_of_iterations: int = -1) -> None:
            sent = 0
            while count <= 0 or sent < count:
                events = demo_events(stale_seconds=max(interval * 3, 30))
                for event in events:
                    await self.put_queue(event.to_xml())
                sent += 1
                print(f"[+] batch {sent}: {len(events)} events queued -> {config['COT_URL']}", flush=True)
                if count <= 0 or sent < count:
                    await asyncio.sleep(interval)
            finished.set()
            await asyncio.Event().wait()  # idle; main() cancels everything

    clitool = pytak.CLITool(config)
    await clitool.setup()
    clitool.add_tasks({DemoSender(clitool.tx_queue, config)})
    cli_task = asyncio.create_task(clitool.run())
    done_task = asyncio.create_task(finished.wait())
    await asyncio.wait({cli_task, done_task}, return_when=asyncio.FIRST_COMPLETED)
    if cli_task.done():  # workers died (e.g. connection error) -> surface it
        done_task.cancel()
        cli_task.result()
        return
    # --count reached: let TXWorker flush the queue, then shut down.
    while not clitool.tx_queue.empty():
        await asyncio.sleep(0.1)
    await asyncio.sleep(1)
    for task in clitool.running_tasks:
        task.cancel()
    cli_task.cancel()
    await asyncio.gather(cli_task, *clitool.running_tasks, return_exceptions=True)
    print("[i] done", flush=True)


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--config", type=Path, default=DEFAULT_CONFIG)
    ap.add_argument("--count", type=int, default=0, help="number of batches to send (0 = forever)")
    ap.add_argument("--dry-run", action="store_true", help="print CoT XML and exit")
    args = ap.parse_args()

    if args.dry_run:
        for event in demo_events(stale_seconds=60):
            print(event.to_xml().decode())
        return

    config = load_config(args.config)
    try:
        asyncio.run(run(config, args.count))
    except KeyboardInterrupt:
        print("\n[i] stopped")
    except (ConnectionRefusedError, OSError) as exc:
        print(f"[x] cannot reach {config['COT_URL']}: {exc}", file=sys.stderr)
        sys.exit(1)


if __name__ == "__main__":
    main()
