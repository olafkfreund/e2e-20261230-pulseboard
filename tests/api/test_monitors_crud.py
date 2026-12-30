# Criterion (AC#3): GET /api/monitors returns all monitors as a list sorted by
# name, ignoring case. GET /api/monitors/{id} returns one, and 404 for an
# unknown id. DELETE /api/monitors/{id} returns 204.
import json
import os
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
        f"{base_url}{path}", data=data, method=method, headers=headers
    )
    try:
        with urllib.request.urlopen(req, timeout=10) as resp:
            raw = resp.read()
            return resp.status, (json.loads(raw) if raw else None)
    except urllib.error.HTTPError as exc:
        raw = exc.read()
        try:
            payload = json.loads(raw) if raw else None
        except ValueError:
            payload = raw
        return exc.code, payload


@pytest.fixture
def created_ids():
    ids = []
    yield ids
    for monitor_id in ids:
        _request("DELETE", f"/api/monitors/{monitor_id}")


def _create(created_ids, name):
    status, body = _request(
        "POST",
        "/api/monitors",
        {"name": name, "url": "http://127.0.0.1:9/", "interval_seconds": 3600},
    )
    assert status == 201
    created_ids.append(body["id"])
    return body


def test_list_monitors_sorted_by_name_ignoring_case(created_ids):
    prefix = uuid.uuid4().hex
    names = [f"{prefix}-B", f"{prefix}-a", f"{prefix}-C"]
    for name in names:
        _create(created_ids, name)

    status, body = _request("GET", "/api/monitors")

    assert status == 200
    assert isinstance(body, list)
    listed = [m["name"] for m in body if m["name"].startswith(prefix)]
    assert listed == [f"{prefix}-a", f"{prefix}-B", f"{prefix}-C"]


def test_list_monitors_whole_list_sorted_ignoring_case(created_ids):
    prefix = uuid.uuid4().hex
    for name in (f"{prefix}-Z", f"{prefix}-m"):
        _create(created_ids, name)

    status, body = _request("GET", "/api/monitors")

    assert status == 200
    names = [m["name"] for m in body]
    assert names == sorted(names, key=str.lower)


def test_get_monitor_by_id_returns_that_monitor(created_ids):
    name = f"get-{uuid.uuid4().hex}"
    created = _create(created_ids, name)

    status, body = _request("GET", f"/api/monitors/{created['id']}")

    assert status == 200
    assert body["id"] == created["id"]
    assert body["name"] == name


def test_get_monitor_unknown_id_returns_404():
    status, body = _request("GET", "/api/monitors/999999999")

    assert status == 404
    assert "detail" in body


def test_delete_monitor_returns_204_and_removes_it():
    name = f"del-{uuid.uuid4().hex}"
    status, created = _request(
        "POST",
        "/api/monitors",
        {"name": name, "url": "http://127.0.0.1:9/", "interval_seconds": 3600},
    )
    assert status == 201

    del_status, _ = _request("DELETE", f"/api/monitors/{created['id']}")
    assert del_status == 204

    get_status, _ = _request("GET", f"/api/monitors/{created['id']}")
    assert get_status == 404
