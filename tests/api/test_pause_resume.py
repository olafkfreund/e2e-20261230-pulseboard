# AC#9: POST /api/monitors/{id}/pause and POST /api/monitors/{id}/resume return
# 200 with the monitor. A paused monitor is not checked. After resuming, the
# next check comes within 2 seconds.
import json
import os
import time
import urllib.error
import urllib.request
import uuid

import pytest


def _base():
    return os.environ["TFACTORY_TARGET_URL"]


def _call(method, path, body=None):
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(
        _base() + path,
        data=data,
        method=method,
        headers={"Content-Type": "application/json"},
    )
    try:
        with urllib.request.urlopen(req, timeout=10) as resp:
            raw = resp.read()
            return resp.status, (json.loads(raw) if raw else None)
    except urllib.error.HTTPError as exc:
        raw = exc.read()
        return exc.code, (json.loads(raw) if raw else None)


def _checks(monitor_id):
    status, body = _call("GET", f"/api/monitors/{monitor_id}/checks?limit=100")
    assert status == 200
    return body


def _wait_for_checks(monitor_id, at_least, timeout):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if len(_checks(monitor_id)) >= at_least:
            return True
        time.sleep(0.05)
    return len(_checks(monitor_id)) >= at_least


@pytest.fixture
def monitor():
    name = f"pause-{uuid.uuid4().hex}"
    status, mon = _call(
        "POST",
        "/api/monitors",
        {
            "name": name,
            "url": _base() + "/health",
            "interval_seconds": 3600,
            "timeout_seconds": 5,
        },
    )
    assert status == 201
    yield mon
    _call("DELETE", f"/api/monitors/{mon['id']}")


def test_pause_returns_200_with_paused_monitor(monitor):
    status, body = _call("POST", f"/api/monitors/{monitor['id']}/pause")
    assert status == 200
    assert body["id"] == monitor["id"]
    assert body["paused"] is True


def test_resume_returns_200_with_unpaused_monitor(monitor):
    _call("POST", f"/api/monitors/{monitor['id']}/pause")
    status, body = _call("POST", f"/api/monitors/{monitor['id']}/resume")
    assert status == 200
    assert body["id"] == monitor["id"]
    assert body["paused"] is False


def test_paused_monitor_is_not_checked(monitor):
    assert _wait_for_checks(monitor["id"], 1, 5)
    status, _ = _call("POST", f"/api/monitors/{monitor['id']}/pause")
    assert status == 200
    before = len(_checks(monitor["id"]))
    time.sleep(3)
    assert len(_checks(monitor["id"])) == before


def test_resume_triggers_check_within_2_seconds(monitor):
    assert _wait_for_checks(monitor["id"], 1, 5)
    _call("POST", f"/api/monitors/{monitor['id']}/pause")
    before = len(_checks(monitor["id"]))
    status, _ = _call("POST", f"/api/monitors/{monitor['id']}/resume")
    assert status == 200
    assert _wait_for_checks(monitor["id"], before + 1, 2)
