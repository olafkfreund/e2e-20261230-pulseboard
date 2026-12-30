"""HTTP probing: one GET request per check, never following redirects."""

from __future__ import annotations

import asyncio
import time
from dataclasses import dataclass

import httpx

from pulseboard.timeutil import utcnow_iso


@dataclass
class CheckResult:
    at: str
    ok: bool
    status_code: int | None
    duration_ms: int
    error: str | None


def _format_seconds(seconds: float) -> str:
    if float(seconds).is_integer():
        return str(int(seconds))
    return f"{seconds:g}"


def _describe(exc: BaseException) -> str:
    reason = str(exc).strip()
    return reason or type(exc).__name__


async def _get(client: httpx.AsyncClient | None, url: str, timeout: httpx.Timeout) -> httpx.Response:
    if client is not None:
        return await client.get(url, timeout=timeout, follow_redirects=False)
    async with httpx.AsyncClient(timeout=timeout, follow_redirects=False) as own_client:
        return await own_client.get(url)


async def probe(
    url: str,
    timeout_seconds: float,
    client: httpx.AsyncClient | None = None,
) -> CheckResult:
    """Perform exactly one GET against ``url`` and report the outcome.

    The check is ok iff a response with a status from 200 to 399 arrives within
    ``timeout_seconds``. Redirects are not followed. This function never raises
    (task cancellation is still propagated).
    """
    at = utcnow_iso()
    started = time.monotonic()
    status_code: int | None = None
    error: str | None = None
    ok = False

    try:
        response = await asyncio.wait_for(
            _get(client, url, httpx.Timeout(timeout_seconds)),
            timeout=timeout_seconds,
        )
    except (TimeoutError, asyncio.TimeoutError, httpx.TimeoutException):
        error = f"timeout after {_format_seconds(timeout_seconds)}s"
    except Exception as exc:  # noqa: BLE001 - a probe must never raise
        error = f"connection error: {_describe(exc)}"
    else:
        status_code = response.status_code
        if 200 <= status_code <= 399:
            ok = True
        else:
            error = f"HTTP {status_code}"

    duration_ms = max(0, int(round((time.monotonic() - started) * 1000)))
    return CheckResult(
        at=at,
        ok=ok,
        status_code=status_code,
        duration_ms=duration_ms,
        error=error,
    )
