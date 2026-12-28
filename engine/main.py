"""Run the middleware: alerts -> incidents -> fusion engine -> CoT -> TAK server.

Usage:
    python -m engine.main scenarios/demo_timeline.yaml                 # live, until Ctrl+C
    python -m engine.main scenarios/demo_timeline.yaml --speed 5       # five times faster
    python -m engine.main scenarios/demo_timeline.yaml --hold-at 75    # stop the scenario at t = 75 s
    python -m engine.main scenarios/demo_timeline.yaml --hold-at 75 --dry-run   # print the CoT, send nothing

The displayed times follow the scenario (H-hour 12:00, the reference scenario starts at 13:15); with --real-time the
scenario starts now and H-hour is moved accordingly. On exit all objects are removed
from the map; if the program fails, they expire after the stale time (NFR5).
"""

from __future__ import annotations

import argparse
import asyncio
import datetime as dt
import sys
import time
import xml.etree.ElementTree as ET
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from engine.alerts import alert_to_dict
from engine.assess import H_HOUR
from engine.config import DEFAULT_PATH, EngineConfig, load_config
from engine.cot import chat_event, delete_event, presence_event
from engine.eventlog import EventLog
from engine.hello_cot import DEFAULT_CONFIG as CONNECTION_CONFIG, load_config as load_connection
from engine.indicators import IndicatorEngine
from engine.ingest import Ingestor, IngestResult
from engine.propagation import FusionEngine
from engine.recommend import Recommendation, Recommender
from engine.scenario import Scenario, load_scenario
from engine.simulator import AlertSource, ScenarioClock, ScenarioSimulator
from engine.tls import describe as describe_tls
from engine.translator import CotObject, Translator

ENGINE_UID, ENGINE_CALLSIGN = "MDO-ENGINE", "MDO ENGINE"
ROOT = Path(__file__).resolve().parent.parent


def utc_now() -> dt.datetime:
    return dt.datetime.now(dt.timezone.utc)


@dataclass(frozen=True)
class Message:
    uid: str
    kind: str  # kind of CotObject, or chat, delete, presence
    reason: str  # change, heartbeat, chat, delete
    xml: bytes
    ingested: float | None = None  # perf_counter() of the alert that caused it, for NFR1
    text: str | None = None  # chat only


class Pipeline:
    """All processing stages without any I/O, so that it can also run offline and in tests."""

    def __init__(self, sc: Scenario, cfg: EngineConfig, log: EventLog, tz: dt.tzinfo = dt.timezone.utc):
        self.cfg, self.log = cfg, log
        self.ingestor = Ingestor(sc.topology, cfg)
        self.fusion = FusionEngine(sc.topology, cfg)
        self.indicators = IndicatorEngine(sc.topology, sc.h_hour, cfg.hysteresis)
        self.recommender = Recommender(sc.topology, sc.h_hour)
        self.translator = Translator(sc.topology, cfg, sc.h_hour, tz)
        self.advice: dict[str, Recommendation] = {}
        self.objects: dict[str, CotObject] = {}
        self.next_expiry: dt.datetime | None = None
        self._dirty = True
        self._ingested: float | None = None

    def ingest(self, raw: dict[str, Any], now: dt.datetime) -> IngestResult:
        received = time.perf_counter()
        result = self.ingestor.submit(raw)
        self.log.write("alert", now, outcome=result.outcome.value, alert=raw, error=result.error)
        if result.changes_picture:
            self._dirty = True
            self._ingested = received if self._ingested is None else self._ingested
        return result

    def due(self, now: dt.datetime) -> bool:
        """True if the picture may have changed since the last update."""
        return self._dirty or (self.next_expiry is not None and now >= self.next_expiry)

    def update(self, now: dt.datetime, full: bool = False) -> list[Message]:
        """Messages to send: changed and removed objects, or the whole picture if ``full``."""
        ingested, self._ingested, self._dirty = self._ingested, None, False
        active = self.ingestor.active(now)
        self.next_expiry = min((i.expires_at for i in active), default=None)
        state = self.fusion.update(active, now)
        picture = self.indicators.update(state)
        for c in state.changes:
            self.log.write("status", now, node=c.node_id, old=c.old.value, new=c.new.value,
                           degradation=round(c.degradation, 4), causes=c.causes)
        for function_id in picture.crossed:
            r = picture[function_id]
            self.log.write("function", now, function=function_id, below=r.below,
                           capability=round(r.capability, 4), mfcr=round(picture.mfcr, 4),
                           ttmi_s=r.ttmi.total_seconds() if r.ttmi is not None else None)

        old_advice, self.advice = self.advice, self.recommender.recommend(state, picture)
        changed_advice = []
        for function_id, rec in self.advice.items():
            old = old_advice.get(function_id)
            best = rec.best.alternative.id if rec.best else None
            if old is not None and best == (old.best.alternative.id if old.best else None):
                continue
            if old is not None:
                changed_advice.append(function_id)
            self.log.write("recommendation", now, function=function_id, alternative=best,
                           verdict=rec.best.verdict.value if rec.best else None,
                           capability=round(rec.best.capability, 4) if rec.best else None,
                           rejected={o.alternative.id: o.verdict.value for o in rec.others})

        previous, self.objects = self.objects, self.translator.translate(state, picture, self.advice)
        wall, messages = utc_now(), []
        for uid in previous.keys() - self.objects.keys():
            messages.append(Message(uid, previous[uid].kind, "delete",
                                    ET.tostring(delete_event(uid, wall), encoding="utf-8"), ingested))
        for uid, o in self.objects.items():
            changed = previous.get(uid) != o
            if changed or full:
                messages.append(Message(uid, o.kind, "change" if changed else "heartbeat",
                                        o.to_xml(wall, self.cfg.stale_s), ingested if changed else None))
        text = self.translator.notification(state, picture, self.advice, changed_advice)
        if text:
            event = chat_event(ENGINE_UID, ENGINE_CALLSIGN, text, wall)
            messages.append(Message(event.get("uid"), "chat", "chat", ET.tostring(event, encoding="utf-8"),
                                    ingested, text))
        return messages

    def presence(self) -> Message:
        lat, lon = self.translator.hq
        event = presence_event(ENGINE_UID, ENGINE_CALLSIGN, lat, lon - 0.01, utc_now(), self.cfg.stale_s,
                               "MDO cyber-visualisation engine.")
        return Message(ENGINE_UID, "presence", "heartbeat", ET.tostring(event, encoding="utf-8"))

    def removal(self) -> list[Message]:
        """Delete every displayed object and finally the engine's own marker."""
        wall = utc_now()
        kinds = {uid: o.kind for uid, o in self.objects.items()} | {ENGINE_UID: "presence"}
        return [Message(uid, kind, "delete", ET.tostring(delete_event(uid, wall), encoding="utf-8"))
                for uid, kind in kinds.items()]


def replay(pipeline: Pipeline, sc: Scenario, until: float) -> list[Message]:
    """Run the scenario offline up to time ``until`` and return everything that would be sent."""
    messages: list[Message] = []
    pending = [a for a in sc.alerts if a.t <= until]
    for t in sorted({0.0, until} | {a.t for a in pending} | {a.t + a.alert.ttl for a in pending}):
        if t > until:
            break
        now = sc.start + dt.timedelta(seconds=t)
        while pending and pending[0].t <= t:
            pipeline.ingest(alert_to_dict(pending.pop(0).alert), now)
        messages += pipeline.update(now)
    return messages


class ConnectionConfigError(RuntimeError):
    """The connection cannot work with these settings, so retrying is useless."""


class TakLink:
    """Connection to the TAK server with automatic reconnection (NFR6).

    PyTAK opens the TCP or TLS stream. Its standard workers do not notice when the
    server closes the connection, so the reading and writing loops are implemented here.
    While disconnected only chat messages are kept: after reconnection the caller
    sends the complete current picture, so older updates would be obsolete.
    """

    def __init__(self, config, log: EventLog, presence, on_connect):
        self.config, self.log, self._presence, self._on_connect = config, log, presence, on_connect
        self.connected = False
        self._last_note: str | None = None
        self.ready = asyncio.Event()  # set after the first connection
        self._queue: asyncio.Queue[Message] = asyncio.Queue()

    def send(self, messages: list[Message]) -> None:
        for m in messages:
            if self.connected or m.kind == "chat":
                self._queue.put_nowait(m)

    async def flush(self, timeout: float = 5.0) -> None:
        if self.connected:
            try:
                await asyncio.wait_for(self._queue.join(), timeout)
                # OTS discards what it has not processed yet when a client disconnects.
                await asyncio.sleep(2.0)
            except asyncio.TimeoutError:
                pass

    async def run(self) -> None:
        import pytak

        from engine import tls
        tls.install()
        delay = 1.0
        while True:
            writer = None
            try:
                try:
                    reader, writer = await pytak.protocol_factory(self.config)
                except (SyntaxError, ValueError) as exc:  # PyTAK: bad URL, missing or wrong certificate
                    raise ConnectionConfigError(str(exc.__cause__ or exc)) from exc
                await self._write(writer, self._presence())
                await self._accepted(reader)
                delay, self.connected = 1.0, True
                self._note("connected", tls=tls.negotiated(writer))
                self.ready.set()
                self._on_connect()
                await self._serve(reader, writer)
            except (OSError, EOFError) as exc:
                self._note("disconnected", error=str(exc) or type(exc).__name__)
            finally:
                self.connected = False
                if writer is not None:
                    writer.close()
            self._queue = self._only_chat()
            await asyncio.sleep(delay)
            delay = min(delay * 2, 10.0)

    @staticmethod
    async def _accepted(reader, wait_s: float = 1.0) -> None:
        """Wait until the server can take messages.

        OTS opens its message channel only after the presence. With TLS 1.3 a server also
        refuses a client certificate only after the handshake has finished on this side.
        """
        try:
            async with asyncio.timeout(wait_s):
                while await reader.read(65536):
                    pass
        except TimeoutError:
            return
        raise EOFError("server closed the connection")

    async def _serve(self, reader, writer) -> None:
        async def read() -> None:
            while await reader.read(65536):  # messages of other clients are not used
                pass
            raise EOFError("server closed the connection")

        async def write() -> None:
            while True:
                m = await self._queue.get()
                try:
                    await self._write(writer, m)
                finally:
                    self._queue.task_done()

        tasks = [asyncio.create_task(read()), asyncio.create_task(write())]
        try:
            done, _ = await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
            for t in done:
                t.result()
        finally:
            for t in tasks:
                t.cancel()
            await asyncio.gather(*tasks, return_exceptions=True)

    async def _write(self, writer, m: Message) -> None:
        writer.write(m.xml)
        await writer.drain()
        latency = None if m.ingested is None else round((time.perf_counter() - m.ingested) * 1000, 2)
        self.log.write("cot", uid=m.uid, kind=m.kind, reason=m.reason, latency_ms=latency, xml=m.xml.decode())

    def _only_chat(self) -> asyncio.Queue[Message]:
        kept: asyncio.Queue[Message] = asyncio.Queue()
        while not self._queue.empty():
            m = self._queue.get_nowait()
            if m.kind == "chat":
                kept.put_nowait(m)
        return kept

    def _note(self, state: str, **fields) -> None:
        self.log.write("connection", state=state, **fields)
        if state != self._last_note:  # repeated failures are only logged
            print(f"[+] connected ({describe_tls(fields.get('tls'))})" if state == "connected" else
                  f"[!] no connection to {self.config['COT_URL']} ({fields.get('error')}), retrying", flush=True)
        self._last_note = state


async def run(pipeline: Pipeline, source: AlertSource, clock: ScenarioClock, link_config,
              stop_at: float | None = None) -> None:
    """Process alerts until cancelled, or until the scenario time ``stop_at``."""
    wake = asyncio.Event()
    heartbeat_at = 0.0

    def resend() -> None:
        nonlocal heartbeat_at
        heartbeat_at = 0.0
        wake.set()

    link = TakLink(link_config, pipeline.log, pipeline.presence, resend)

    async def listen() -> None:
        async for raw in source.alerts():
            pipeline.ingest(raw, clock.now())
            wake.set()

    def start(coroutine) -> None:
        task = asyncio.create_task(coroutine)
        task.add_done_callback(lambda _: wake.set())
        tasks.append(task)

    tasks: list[asyncio.Task] = []
    start(link.run())
    try:
        # The scenario starts only when the server is reachable, so that its beginning is not lost.
        while not link.ready.is_set():
            await wake.wait()
            wake.clear()
            if tasks[0].done():
                tasks[0].result()
        clock.restart()
        start(listen())
        while stop_at is None or clock.elapsed() < stop_at:
            for t in tasks:
                if t.done():
                    t.result()  # an unexpected error must not go unnoticed
            wake.clear()
            now, full = clock.now(), time.monotonic() >= heartbeat_at
            if full or pipeline.due(now):
                if full:
                    heartbeat_at = time.monotonic() + pipeline.cfg.heartbeat_s
                    link.send([pipeline.presence()])
                messages = pipeline.update(now, full)
                link.send(messages)
                for m in messages:
                    if m.text:
                        print(f"[{now.astimezone(pipeline.translator.tz):%H:%M:%S}] {m.text}", flush=True)
            timeout = heartbeat_at - time.monotonic()
            if pipeline.next_expiry is not None:
                timeout = min(timeout, clock.seconds_until(pipeline.next_expiry))
            if stop_at is not None:
                timeout = min(timeout, (stop_at - clock.elapsed()) / clock.speed)
            try:
                await asyncio.wait_for(wake.wait(), max(timeout, 0.01))
            except asyncio.TimeoutError:
                pass
    finally:
        link.send(pipeline.removal())
        await link.flush()
        for t in tasks:
            t.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("timeline", type=Path)
    ap.add_argument("--speed", type=float, default=1.0, help="speed of the scenario (default 1)")
    ap.add_argument("--hold-at", type=float, help="stop the scenario clock at this time (s) and keep the picture")
    ap.add_argument("--real-time", action="store_true", help="start the scenario at the current time")
    ap.add_argument("--exit", action="store_true", help="finish after the last event instead of waiting for Ctrl+C")
    ap.add_argument("--dry-run", action="store_true", help="print the final picture as CoT, do not connect")
    ap.add_argument("--config", type=Path, default=DEFAULT_PATH)
    ap.add_argument("--connection", type=Path, default=CONNECTION_CONFIG)
    ap.add_argument("--log", type=Path, help="event log file (default logs/<scenario>-<time>.jsonl)")
    args = ap.parse_args(argv)
    if args.speed <= 0 or (args.hold_at is not None and args.hold_at < 0):
        ap.error("--speed must be > 0 and --hold-at >= 0")
    if args.exit and args.hold_at is not None:
        ap.error("--exit and --hold-at cannot be combined")

    cfg = load_config(args.config)
    if args.real_time:
        tz, sc = utc_now().astimezone().tzinfo, load_scenario(args.timeline, start=utc_now())
    else:
        tz, sc = dt.timezone.utc, load_scenario(args.timeline, h_hour=H_HOUR)

    if args.dry_run:
        pipeline = Pipeline(sc, cfg, EventLog(), tz)
        replay(pipeline, sc, sc.duration if args.hold_at is None else args.hold_at)
        for o in pipeline.objects.values():
            print(o.to_xml(utc_now(), cfg.stale_s).decode())
        return 0

    path = args.log or ROOT / "logs" / f"{sc.name}-{dt.datetime.now():%Y%m%d-%H%M%S}.jsonl"
    log = EventLog(path)
    log.write("run", sc.start, scenario=sc.name, speed=args.speed, hold_at=args.hold_at, heartbeat_s=cfg.heartbeat_s)
    connection = load_connection(args.connection)
    print(f"[i] {sc.name}: {len(sc.alerts)} alerts, {sc.duration:.0f} s, x{args.speed:g} -> "
          f"{connection['COT_URL']}\n[i] log: {path}\n[i] Ctrl+C stops the engine and clears the map", flush=True)

    async def start_run() -> None:
        clock = ScenarioClock(sc.start, args.speed, args.hold_at)
        await run(Pipeline(sc, cfg, log, tz), ScenarioSimulator(sc, clock), clock, connection,
                  sc.duration if args.exit else None)

    try:
        asyncio.run(start_run())
    except KeyboardInterrupt:
        print("[i] stopped")
    except ConnectionConfigError as exc:
        print(f"[x] {connection['COT_URL']}: {exc}", file=sys.stderr)
        return 1
    finally:
        log.close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
