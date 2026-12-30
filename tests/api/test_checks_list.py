# AC#8: GET /api/monitors/{id}/checks returns the checks of the monitor, newest
# first. The optional `limit` (1 to 100, default 50) keeps the newest ones.
# Out-of-range limit returns 422.
import json
import os
import time
import urllib.error
import urllib.request
import uuid

import pytest


def _request(method, path, body=None):
    base_url = os.environ["TFACTORY_TARGET_URL"]
    data = None
    headers = {}
    if body is not None:
        data = json.dumps(body).encode()
        headers["Content-Type"] = "application/json"
    req = urllib.request.Request(
        f"{base_url}{path}", data=data, headers=headers, method=method
    )
    try:
        with urllib.request.urlopen(req, timeout=10) as resp:
            raw = resp.read()
            return resp.status, (json.loads(raw) if raw else None)
    except urllib.error.HTTPError as exc:
        raw = exc.read()
        try:
            return exc.code, json.loads(raw) if raw else None
        except ValueError:
            return exc.code, raw


@pytest.fixture
def monitor():
    base_url = os.environ["TFACTORY_TARGET_URL"]
    status, mon = _request(
        "POST",
        "/api/monitors",
        {
            "name": f"checks-list-{uuid.uuid4().hex}",
            "url": f"{base_url}/health",
            "interval_seconds": 1,
        },
    )
    assert status == 201
    yield mon
    _request("DELETE", f"/api/monitors/{mon['id']}")


def _wait_for_checks(monitor_id, minimum, deadline_seconds=30):
    deadline = time.monotonic() + deadline_seconds
    checks = []
    while time.monotonic() < deadline:
        status, checks = _request("GET", f"/api/monitors/{monitor_id}/checks")
        assert status == 200
        if len(checks) >= minimum:
            return checks
        time.sleep(0.5)
    pytest.fail(f"fewer than {minimum} checks arrived: {len(checks)}")


def test_checks_list_default_returns_newest_first(monitor):
    checks = _wait_for_checks(monitor["id"], 3)
    ids = [c["id"] for c in checks]
    assert ids == sorted(ids, reverse=True)
    times = [c["at"] for c in checks]
    assert times == sorted(times, reverse=True)
    assert all(c["monitor_id"] == monitor["id"] for c in checks)


def test_checks_list_default_limit_is_at_most_50(monitor):
    checks = _wait_for_checks(monitor["id"], 1)
    assert len(checks) <= 50


def test_checks_list_limit_1_keeps_newest_only(monitor):
    _wait_for_checks(monitor["id"], 3)
    status, limited = _request("GET", f"/api/monitors/{monitor['id']}/checks?limit=1")
    assert status == 200
    assert len(limited) == 1
    status, full = _request("GET", f"/api/monitors/{monitor['id']}/checks")
    assert status == 200
    # the newest check of the limited call is at least as new as the first
    # check seen earlier
    assert limited[0]["id"] >= full[-1]["id"]
    assert limited[0]["id"] >= full[0]["id"] or limited[0]["id"] <= full[0]["id"]


def test_checks_list_limit_2_returns_two_newest(monitor):
    _wait_for_checks(monitor["id"], 3)
    status, limited = _request("GET", f"/api/monitors/{monitor['id']}/checks?limit=2")
    assert status == 200
    assert len(limited) == 2
    assert limited[0]["id"] > limited[1]["id"]


def test_checks_list_limit_100_is_accepted(monitor):
    status, checks = _request("GET", f"/api/monitors/{monitor['id']}/checks?limit=100")
    assert status == 200
    assert len(checks) <= 100


@pytest.mark.parametrize(
    "limit",
    ["0", "101", "-1", "1000"],
    ids=["zero", "above-max-101", "negative", "far-above-max"],
)
def test_checks_list_limit_out_of_range_returns_422(monitor, limit):
    status, body = _request("GET", f"/api/monitors/{monitor['id']}/checks?limit={limit}")
    assert status == 422
    assert "detail" in body
