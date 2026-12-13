"""Alert sources. The scenario simulator replays a timeline file (FR3, FR10).

The pipeline depends only on ``AlertSource``, so the simulator can be replaced
with an adapter for a real SIEM without changing the other stages.
"""

from __future__ import annotations

import asyncio
import datetime as dt
import math
import time
from typing import Any, AsyncIterator, Callable, Protocol

from engine.alerts import alert_to_dict
from engine.scenario import Scenario


class AlertSource(Protocol):
    def alerts(self) -> AsyncIterator[dict[str, Any]]:
        """Yield raw alerts in the documented JSON format as they are detected."""


class ScenarioClock:
    """Operational time: starts with the scenario, may run faster or stop at a given moment."""

    def __init__(self, start: dt.datetime, speed: float = 1.0, hold_at: float | None = None,
                 timer: Callable[[], float] = time.monotonic):
        if speed <= 0:
            raise ValueError("speed must be > 0")
        self.start, self.speed, self.hold_at, self._timer = start, speed, hold_at, timer
        self.restart()

    def restart(self) -> None:
        self._t0 = self._timer()

    def elapsed(self) -> float:
        t = (self._timer() - self._t0) * self.speed
        return t if self.hold_at is None else min(t, self.hold_at)

    def now(self) -> dt.datetime:
        return self.start + dt.timedelta(seconds=self.elapsed())

    def seconds_until(self, when: dt.datetime) -> float:
        """Real seconds until an operational time; infinite if the clock stops before it."""
        t = (when - self.start).total_seconds()
        if self.hold_at is not None and t > self.hold_at:
            return math.inf
        return (t - self.elapsed()) / self.speed

    async def sleep_until(self, t: float) -> None:
        """Wait until scenario time t; waits forever if the clock stops before it."""
        if self.hold_at is not None and t > self.hold_at:
            await asyncio.Event().wait()
        while (left := t - self.elapsed()) > 0:
            await asyncio.sleep(left / self.speed)


class ScenarioSimulator:
    def __init__(self, scenario: Scenario, clock: ScenarioClock):
        self.scenario, self.clock = scenario, clock

    async def alerts(self) -> AsyncIterator[dict[str, Any]]:
        for item in self.scenario.alerts:
            await self.clock.sleep_until(item.t)
            yield alert_to_dict(item.alert)
