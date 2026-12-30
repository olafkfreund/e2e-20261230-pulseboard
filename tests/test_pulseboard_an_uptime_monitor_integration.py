"""Integration tests: the JSON API with the real scheduler against a local target server."""

from __future__ import annotations

import sqlite3
import time
from typing import Any

import pytest
from conftest import TargetServer, wait_until
from fastapi.testclient import TestClient

MONITOR_KEYS = {
    "id",
    "name",
    "url",
    "interval_seconds",
    "timeout_seconds",
    "paused",
    "state",
    "last_checked_at",
}


def _create(client: TestClient, name: str, url: str, **extra: Any) -> dict[str, Any]:
    response = client.post("/api/monitors", json={"name": name, "url": url, **extra})
    assert response.status_code == 201, response.text
    return response.json()


def _checks(client: TestClient, monitor_id: int, limit: int = 100) -> list[dict[str, Any]]:
    response = client.get(f"/api/monitors/{monitor_id}/checks", params={"limit": limit})
    assert response.status_code == 200, response.text
    return response.json()


def _monitor(client: TestClient, monitor_id: int) -> dict[str, Any]:
    response = client.get(f"/api/monitors/{monitor_id}")
    assert response.status_code == 200, response.text
    return response.json()


def _incidents(client: TestClient, monitor_id: int, open_only: bool = False):
    params = {"open": "true"} if open_only else {}
    response = client.get("/api/incidents", params=params)
    assert response.status_code == 200, response.text
    return [i for i in response.json() if i["monitor_id"] == monitor_id]


# -- health & validation --------------------------------------------------------


def test_health(client: TestClient):
    response = client.get("/health")
    assert response.status_code == 200
    assert response.json() == {"status": "ok"}


def test_create_returns_201_with_defaults(client_no_scheduler: TestClient):
    body = _create(client_no_scheduler, "  Site  ", "http://127.0.0.1:9/")
    assert set(body) == MONITOR_KEYS
    assert isinstance(body["id"], int)
    assert body["name"] == "Site"
    assert body["url"] == "http://127.0.0.1:9/"
    assert body["interval_seconds"] == 60
    assert body["timeout_seconds"] == 5
    assert body["paused"] is False
    assert body["state"] == "unknown"
    assert body["last_checked_at"] is None


def test_create_with_explicit_interval_and_timeout(client_no_scheduler: TestClient):
    body = _create(
        client_no_scheduler,
        "x",
        "https://example.invalid/",
        interval_seconds=3600,
        timeout_seconds=30,
    )
    assert body["interval_seconds"] == 3600
    assert body["timeout_seconds"] == 30


def test_duplicate_name_returns_409(client_no_scheduler: TestClient):
    _create(client_no_scheduler, "Alpha", "http://127.0.0.1:9/")
    response = client_no_scheduler.post(
        "/api/monitors", json={"name": "  alpha ", "url": "http://127.0.0.1:9/other"}
    )
    assert response.status_code == 409
    assert "detail" in response.json()
    assert len(client_no_scheduler.get("/api/monitors").json()) == 1


@pytest.mark.parametrize(
    "payload",
    [
        {"name": "", "url": "http://a.example/"},
        {"name": "   ", "url": "http://a.example/"},
        {"url": "http://a.example/"},
        {"name": "n"},
        {"name": "n", "url": "ftp://a.example/"},
        {"name": "n", "url": "a.example/path"},
        {"name": "n", "url": "/relative"},
        {"name": "n", "url": "http://"},
        {"name": "n", "url": "http://a.example/", "interval_seconds": 0},
        {"name": "n", "url": "http://a.example/", "interval_seconds": 3601},
        {"name": "n", "url": "http://a.example/", "timeout_seconds": 0},
        {"name": "n", "url": "http://a.example/", "timeout_seconds": 31},
        {"name": "n", "url": "http://a.example/", "interval_seconds": "abc"},
    ],
)
def test_invalid_create_returns_422(client_no_scheduler: TestClient, payload: dict):
    response = client_no_scheduler.post("/api/monitors", json=payload)
    assert response.status_code == 422
    assert "detail" in response.json()
    assert client_no_scheduler.get("/api/monitors").json() == []


# -- list / get / delete ----------------------------------------------------------


def test_list_sorted_by_name_ignoring_case(client_no_scheduler: TestClient):
    for name in ["charlie", "Bravo", "alpha", "Delta"]:
        _create(client_no_scheduler, name, "http://127.0.0.1:9/")
    names = [m["name"] for m in client_no_scheduler.get("/api/monitors").json()]
    assert names == ["alpha", "Bravo", "charlie", "Delta"]


def test_get_and_404(client_no_scheduler: TestClient):
    created = _create(client_no_scheduler, "one", "http://127.0.0.1:9/")
    assert _monitor(client_no_scheduler, created["id"]) == created
    for method, path in [
        ("get", "/api/monitors/9999"),
        ("delete", "/api/monitors/9999"),
        ("post", "/api/monitors/9999/pause"),
        ("post", "/api/monitors/9999/resume"),
        ("get", "/api/monitors/9999/checks"),
    ]:
        response = getattr(client_no_scheduler, method)(path)
        assert response.status_code == 404, path
        assert "detail" in response.json()


def test_delete_removes_monitor_checks_and_incidents(
    client: TestClient, target_server: TargetServer, db_path: str
):
    monitor = _create(client, "down", target_server.url("/fail"), interval_seconds=1)
    mid = monitor["id"]
    wait_until(lambda: _incidents(client, mid, open_only=True), timeout=6)

    response = client.delete(f"/api/monitors/{mid}")
    assert response.status_code == 204
    assert response.content == b""
    assert client.get(f"/api/monitors/{mid}").status_code == 404
    assert client.get(f"/api/monitors/{mid}/checks").status_code == 404
    assert _incidents(client, mid) == []

    time.sleep(1.5)  # no further checks are stored for the deleted monitor
    with sqlite3.connect(db_path) as conn:
        checks = conn.execute("SELECT COUNT(*) FROM checks WHERE monitor_id = ?", (mid,))
        assert checks.fetchone()[0] == 0
        incidents = conn.execute("SELECT COUNT(*) FROM incidents WHERE monitor_id = ?", (mid,))
        assert incidents.fetchone()[0] == 0


# -- scheduling -------------------------------------------------------------------


def test_first_check_within_two_seconds(client: TestClient, target_server: TargetServer):
    start = time.monotonic()
    monitor = _create(client, "fast", target_server.url("/ok"))
    checks = wait_until(lambda: _checks(client, monitor["id"]), timeout=2)
    assert time.monotonic() - start < 2.0
    check = checks[0]
    assert check["ok"] is True
    assert check["status_code"] == 200
    assert check["error"] is None
    assert check["monitor_id"] == monitor["id"]
    assert isinstance(check["duration_ms"], int) and check["duration_ms"] >= 0
    updated = _monitor(client, monitor["id"])
    assert updated["state"] == "up"
    assert updated["last_checked_at"] == check["at"]


def test_interval_is_respected(client: TestClient, target_server: TargetServer):
    monitor = _create(client, "every-second", target_server.url("/ok"), interval_seconds=1)
    wait_until(lambda: _checks(client, monitor["id"]), timeout=2)
    time.sleep(3.2)
    count = len(_checks(client, monitor["id"]))
    assert 3 <= count <= 6


def test_long_interval_does_not_recheck(client: TestClient, target_server: TargetServer):
    monitor = _create(client, "slow-interval", target_server.url("/ok"), interval_seconds=60)
    wait_until(lambda: _checks(client, monitor["id"]), timeout=2)
    time.sleep(1.5)
    assert len(_checks(client, monitor["id"])) == 1


def test_redirect_counts_as_ok(client: TestClient, target_server: TargetServer):
    monitor = _create(client, "redirect", target_server.url("/redirect"))
    checks = wait_until(lambda: _checks(client, monitor["id"]), timeout=2)
    assert checks[0]["ok"] is True
    assert checks[0]["status_code"] == 302
    assert _monitor(client, monitor["id"])["state"] == "up"


def test_slow_monitor_does_not_delay_fast_one(client: TestClient, target_server: TargetServer):
    slow = _create(
        client, "slow", target_server.url("/slow?s=4"), timeout_seconds=5, interval_seconds=1
    )
    wait_until(lambda: target_server.hit_count("/slow") >= 1, timeout=2)
    start = time.monotonic()
    fast = _create(client, "fast", target_server.url("/ok"), interval_seconds=1)
    wait_until(lambda: _checks(client, fast["id"]), timeout=2)
    assert time.monotonic() - start < 2.0
    assert _checks(client, slow["id"]) == []  # slow check still in flight
    slow_checks = wait_until(lambda: _checks(client, slow["id"]), timeout=6)
    assert slow_checks[0]["ok"] is True
    assert slow_checks[0]["duration_ms"] >= 3500


def test_single_failure_keeps_state(client: TestClient, target_server: TargetServer):
    monitor = _create(client, "fails", target_server.url("/fail"), interval_seconds=60)
    checks = wait_until(lambda: _checks(client, monitor["id"]), timeout=2)
    assert checks[0]["ok"] is False
    assert checks[0]["status_code"] == 500
    assert _monitor(client, monitor["id"])["state"] == "unknown"
    assert _incidents(client, monitor["id"]) == []


def test_down_opens_one_incident_and_recovery_closes_it(
    client: TestClient, target_server: TargetServer
):
    target_server.set_toggle(False, "svc")
    monitor = _create(client, "svc", target_server.url("/toggle/svc"), interval_seconds=1)
    mid = monitor["id"]

    wait_until(lambda: _monitor(client, mid)["state"] == "down", timeout=5)
    checks = _checks(client, mid)
    oldest_first = list(reversed(checks))
    assert [c["ok"] for c in oldest_first[:2]] == [False, False]
    open_incidents = _incidents(client, mid, open_only=True)
    assert len(open_incidents) == 1
    incident = open_incidents[0]
    assert incident["started_at"] == oldest_first[0]["at"]
    assert incident["ended_at"] is None

    # Further failures do not open a second incident.
    wait_until(lambda: len(_checks(client, mid)) >= 3, timeout=3)
    assert len(_incidents(client, mid)) == 1

    target_server.set_toggle(True, "svc")
    wait_until(lambda: _monitor(client, mid)["state"] == "up", timeout=4)
    assert _incidents(client, mid, open_only=True) == []
    closed = _incidents(client, mid)
    assert len(closed) == 1
    assert closed[0]["id"] == incident["id"]
    first_ok = next(c for c in reversed(_checks(client, mid)) if c["ok"])
    assert closed[0]["ended_at"] == first_ok["at"]
    assert closed[0]["started_at"] == incident["started_at"]


def test_incidents_ordering_and_open_filter(client: TestClient, target_server: TargetServer):
    target_server.set_toggle(False, "a")
    a = _create(client, "a", target_server.url("/toggle/a"), interval_seconds=1)
    wait_until(lambda: _incidents(client, a["id"], open_only=True), timeout=5)
    time.sleep(1.1)  # make the second incident start strictly later
    target_server.set_toggle(False, "b")
    b = _create(client, "b", target_server.url("/toggle/b"), interval_seconds=1)
    wait_until(lambda: _incidents(client, b["id"], open_only=True), timeout=5)

    all_incidents = client.get("/api/incidents").json()
    assert [i["monitor_id"] for i in all_incidents] == [b["id"], a["id"]]
    started = [i["started_at"] for i in all_incidents]
    assert started == sorted(started, reverse=True)

    target_server.set_toggle(True, "a")
    wait_until(lambda: not _incidents(client, a["id"], open_only=True), timeout=4)
    open_only = client.get("/api/incidents", params={"open": "true"}).json()
    assert [i["monitor_id"] for i in open_only] == [b["id"]]
    assert all(i["ended_at"] is None for i in open_only)
    assert len(client.get("/api/incidents").json()) == 2


def test_checks_limit_bounds(client: TestClient, target_server: TargetServer):
    monitor = _create(client, "limit", target_server.url("/ok"), interval_seconds=1)
    mid = monitor["id"]
    wait_until(lambda: len(_checks(client, mid)) >= 3, timeout=5)

    one = client.get(f"/api/monitors/{mid}/checks", params={"limit": 1})
    assert one.status_code == 200
    assert len(one.json()) == 1
    newest = _checks(client, mid)
    assert one.json()[0]["id"] == max(c["id"] for c in newest)
    assert [c["id"] for c in newest] == sorted((c["id"] for c in newest), reverse=True)
    assert client.get(f"/api/monitors/{mid}/checks", params={"limit": 100}).status_code == 200
    for bad in (0, 101, -1):
        response = client.get(f"/api/monitors/{mid}/checks", params={"limit": bad})
        assert response.status_code == 422, bad
        assert "detail" in response.json()


def test_pause_stops_checks_and_resume_restarts(client: TestClient, target_server: TargetServer):
    monitor = _create(client, "pausable", target_server.url("/ok"), interval_seconds=1)
    mid = monitor["id"]
    wait_until(lambda: _checks(client, mid), timeout=2)

    paused = client.post(f"/api/monitors/{mid}/pause")
    assert paused.status_code == 200
    assert paused.json()["paused"] is True
    time.sleep(0.3)
    count = len(_checks(client, mid))
    time.sleep(2.0)
    assert len(_checks(client, mid)) == count
    assert _monitor(client, mid)["paused"] is True

    start = time.monotonic()
    resumed = client.post(f"/api/monitors/{mid}/resume")
    assert resumed.status_code == 200
    assert resumed.json()["paused"] is False
    wait_until(lambda: len(_checks(client, mid)) > count, timeout=2)
    assert time.monotonic() - start < 2.0


def test_summary(client: TestClient, target_server: TargetServer):
    assert client.get("/api/summary").json() == {
        "total": 0,
        "up": 0,
        "down": 0,
        "unknown": 0,
        "paused": 0,
    }
    up = _create(client, "up", target_server.url("/ok"), interval_seconds=1)
    down = _create(client, "down", target_server.url("/fail"), interval_seconds=1)
    _create(client, "unknown", target_server.url("/fail"), interval_seconds=3600)
    paused_up = _create(client, "paused", target_server.url("/ok"), interval_seconds=1)

    wait_until(lambda: _monitor(client, up["id"])["state"] == "up", timeout=3)
    wait_until(lambda: _monitor(client, paused_up["id"])["state"] == "up", timeout=3)
    wait_until(lambda: _monitor(client, down["id"])["state"] == "down", timeout=5)
    assert client.post(f"/api/monitors/{paused_up['id']}/pause").status_code == 200

    summary = client.get("/api/summary").json()
    assert summary == {"total": 4, "up": 1, "down": 1, "unknown": 1, "paused": 1}
    assert summary["up"] + summary["down"] + summary["unknown"] + summary["paused"] == 4


def test_api_rejects_non_json_body(client_no_scheduler: TestClient):
    response = client_no_scheduler.post(
        "/api/monitors", content=b"not json", headers={"Content-Type": "application/json"}
    )
    assert response.status_code == 422
    assert "detail" in response.json()
