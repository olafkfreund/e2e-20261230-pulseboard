"""Background scheduler that runs every active monitor's check on its interval."""

from __future__ import annotations

import asyncio
import logging
import time
from collections.abc import Awaitable, Callable
from typing import Any

import httpx

from pulseboard import checker
from pulseboard.db import Repository
from pulseboard.timeutil import parse_iso, utcnow

logger = logging.getLogger(__name__)

ProbeFn = Callable[..., Awaitable[checker.CheckResult]]


class Scheduler:
    """Ticks periodically and launches one independent task per due monitor.

    ``next_due`` holds monotonic timestamps. Slow checks never delay other
    monitors because each check runs in its own asyncio task, and at most one
    check per monitor is in flight at a time.

    ``notify`` and ``forget`` may be called from the event loop thread or from
    worker threads (e.g. synchronous request handlers).
    """

    def __init__(
        self,
        repo: Repository,
        *,
        tick_seconds: float = 0.25,
        probe: ProbeFn = checker.probe,
    ) -> None:
        self._repo = repo
        self._tick_seconds = tick_seconds
        self._probe = probe
        self.next_due: dict[int, float] = {}
        self._in_flight: dict[int, asyncio.Task[None]] = {}
        self._loop_task: asyncio.Task[None] | None = None
        self._client: httpx.AsyncClient | None = None
        self._loop: asyncio.AbstractEventLoop | None = None
        self._wake: asyncio.Event | None = None

    # -- lifecycle -------------------------------------------------------------

    async def start(self) -> None:
        if self._loop_task is not None:
            return
        self._loop = asyncio.get_running_loop()
        self._wake = asyncio.Event()
        self._client = httpx.AsyncClient(follow_redirects=False)
        self._loop_task = asyncio.create_task(self._run(), name="pulseboard-scheduler")

    async def stop(self) -> None:
        loop_task, self._loop_task = self._loop_task, None
        tasks = list(self._in_flight.values())
        if loop_task is not None:
            loop_task.cancel()
            tasks.append(loop_task)
        for task in self._in_flight.values():
            task.cancel()
        if tasks:
            await asyncio.gather(*tasks, return_exceptions=True)
        self._in_flight.clear()
        self.next_due.clear()
        client, self._client = self._client, None
        if client is not None:
            await client.aclose()
        self._loop = None
        self._wake = None

    # -- external hooks --------------------------------------------------------

    def notify(self, monitor_id: int) -> None:
        """Mark a monitor as due now (after create/resume)."""
        self.next_due[monitor_id] = time.monotonic()
        self._call_in_loop(self._set_wake)

    def forget(self, monitor_id: int) -> None:
        """Cancel any in-flight check and drop scheduling state (delete/pause)."""
        self.next_due.pop(monitor_id, None)
        self._call_in_loop(self._cancel_in_flight, monitor_id)

    # -- internals -------------------------------------------------------------

    def _call_in_loop(self, fn: Callable[..., None], *args: Any) -> None:
        loop = self._loop
        if loop is None or loop.is_closed():
            fn(*args)
            return
        try:
            running = asyncio.get_running_loop()
        except RuntimeError:
            running = None
        if running is loop:
            fn(*args)
        else:
            loop.call_soon_threadsafe(fn, *args)

    def _set_wake(self) -> None:
        if self._wake is not None:
            self._wake.set()

    def _cancel_in_flight(self, monitor_id: int) -> None:
        self.next_due.pop(monitor_id, None)
        task = self._in_flight.pop(monitor_id, None)
        if task is not None:
            task.cancel()

    async def _run(self) -> None:
        while True:
            try:
                self._tick()
            except asyncio.CancelledError:
                raise
            except Exception:  # noqa: BLE001 - the loop must survive any error
                logger.exception("scheduler tick failed")
            wake = self._wake
            if wake is None:
                await asyncio.sleep(self._tick_seconds)
                continue
            try:
                await asyncio.wait_for(wake.wait(), timeout=self._tick_seconds)
            except (TimeoutError, asyncio.TimeoutError):
                pass
            wake.clear()

    def _initial_due(self, monitor: dict[str, Any], now: float) -> float:
        last = monitor["last_checked_at"]
        if not last:
            return now
        try:
            elapsed = (utcnow() - parse_iso(last)).total_seconds()
        except ValueError:
            return now
        remaining = monitor["interval_seconds"] - elapsed
        return now if remaining <= 0 else now + remaining

    def _tick(self) -> None:
        monitors = self._repo.list_monitors()
        now = time.monotonic()
        active: set[int] = set()
        for monitor in monitors:
            monitor_id = monitor["id"]
            if monitor["paused"]:
                self.next_due.pop(monitor_id, None)
                continue
            active.add(monitor_id)
            due = self.next_due.get(monitor_id)
            if due is None:
                due = self._initial_due(monitor, now)
                self.next_due[monitor_id] = due
            if due > now or monitor_id in self._in_flight:
                continue
            self.next_due[monitor_id] = now + monitor["interval_seconds"]
            task = asyncio.create_task(
                self._check(monitor_id, monitor["url"], monitor["timeout_seconds"]),
                name=f"pulseboard-check-{monitor_id}",
            )
            self._in_flight[monitor_id] = task
            task.add_done_callback(lambda t, mid=monitor_id: self._on_done(mid, t))
        # Drop state for monitors that no longer exist.
        for monitor_id in list(self.next_due):
            if monitor_id not in active:
                del self.next_due[monitor_id]

    def _on_done(self, monitor_id: int, task: asyncio.Task[None]) -> None:
        if self._in_flight.get(monitor_id) is task:
            del self._in_flight[monitor_id]

    async def _check(self, monitor_id: int, url: str, timeout_seconds: float) -> None:
        try:
            result = await self._probe(url, timeout_seconds, client=self._client)
            stored = self._repo.record_check(
                monitor_id,
                result.at,
                result.ok,
                result.status_code,
                result.duration_ms,
                result.error,
            )
            if stored is None:
                logger.debug("monitor %s was deleted before its check was stored", monitor_id)
        except asyncio.CancelledError:
            raise
        except Exception:  # noqa: BLE001 - a failing check must not kill the loop
            logger.exception("check for monitor %s failed", monitor_id)
