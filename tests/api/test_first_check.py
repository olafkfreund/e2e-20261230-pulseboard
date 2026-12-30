# Criterion (AC#4): first check within 2 seconds, then every interval_seconds
# (The service checks every non-paused monitor in the background: the first
# time within 2 seconds after it was added, and then every interval_seconds.)
import os
import time
import uuid

import httpx


def _base_url():
    return os.environ["TFACTORY_TARGET_URL"]


def _poll_checks(base_url, monitor_id, min_count, deadline):
    """Poll the checks list until it has min_count entries or deadline passes."""
    checks = []
    while time.monotonic() < deadline:
        resp = httpx.get(f"{base_url}/api/monitors/{monitor_id}/checks", timeout=10)
        assert resp.status_code == 200
        checks = resp.json()
        if len(checks) >= min_count:
            return checks
        time.sleep(0.05)
    resp = httpx.get(f"{base_url}/api/monitors/{monitor_id}/checks", timeout=10)
    return resp.json()


def _create_monitor(base_url, interval_seconds):
    name = f"first-check-{uuid.uuid4().hex}"
    resp = httpx.post(
        f"{base_url}/api/monitors",
        json={
            "name": name,
            "url": f"{base_url}/health",
            "interval_seconds": interval_seconds,
            "timeout_seconds": 5,
        },
        timeout=10,
    )
    assert resp.status_code == 201
    return resp.json()


def test_new_monitor_first_check_within_2_seconds():
    base_url = _base_url()
    monitor = _create_monitor(base_url, 3600)
    try:
        started = time.monotonic()
        checks = _poll_checks(base_url, monitor["id"], 1, started + 2.0)
        assert len(checks) >= 1
        assert checks[0]["monitor_id"] == monitor["id"]
        assert checks[0]["ok"] is True
        assert checks[0]["status_code"] == 200
        current = httpx.get(f"{base_url}/api/monitors/{monitor['id']}", timeout=10).json()
        assert current["last_checked_at"] is not None
        assert current["state"] == "up"
    finally:
        httpx.delete(f"{base_url}/api/monitors/{monitor['id']}", timeout=10)


def test_new_monitor_checked_again_after_interval_seconds():
    base_url = _base_url()
    monitor = _create_monitor(base_url, 3)
    try:
        started = time.monotonic()
        first = _poll_checks(base_url, monitor["id"], 1, started + 2.0)
        assert len(first) >= 1
        # second check follows after interval_seconds (3), with 2s of slack
        checks = _poll_checks(base_url, monitor["id"], 2, started + 3 + 2.0)
        assert len(checks) >= 2
    finally:
        httpx.delete(f"{base_url}/api/monitors/{monitor['id']}", timeout=10)
