# AC#7: GET /api/incidents newest first; open=true
# (GET /api/incidents returns all incidents, newest first. With open=true it
# returns only the open ones.)
import json
import os
import threading
import time
import urllib.error
import urllib.request
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest


def _base():
    return os.environ["TFACTORY_TARGET_URL"].rstrip("/")


def _call(method, path, body=None):
    data = None if body is None else json.dumps(body).encode()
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


class _Target:
    def __init__(self):
        self.status = 500
        outer = self

        class Handler(BaseHTTPRequestHandler):
            def do_GET(self):
                self.send_response(outer.status)
                self.send_header("Content-Length", "0")
                self.end_headers()

            def log_message(self, *args):
                pass

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.url = f"http://127.0.0.1:{self.server.server_address[1]}/"
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()

    def close(self):
        self.server.shutdown()
        self.server.server_close()


@pytest.fixture
def made():
    monitors = []
    targets = []
    yield monitors, targets
    for mid in monitors:
        _call("DELETE", f"/api/monitors/{mid}")
    for t in targets:
        t.close()


def _create_monitor(made, target):
    monitors, _ = made
    status, mon = _call(
        "POST",
        "/api/monitors",
        {
            "name": f"inc-{uuid.uuid4().hex}",
            "url": target.url,
            "interval_seconds": 1,
            "timeout_seconds": 2,
        },
    )
    assert status == 201
    monitors.append(mon["id"])
    return mon["id"]


def _incidents(mid, open_only=False):
    path = "/api/incidents" + ("?open=true" if open_only else "")
    status, body = _call("GET", path)
    assert status == 200
    return [i for i in body if i["monitor_id"] == mid]


def _wait_for(fn, timeout=25):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        result = fn()
        if result:
            return result
        time.sleep(0.5)
    return fn()


def _make_incident(made, close=False):
    _, targets = made
    target = _Target()
    targets.append(target)
    mid = _create_monitor(made, target)
    assert _wait_for(lambda: _incidents(mid)), "incident did not open"
    if close:
        target.status = 200
        assert _wait_for(
            lambda: [i for i in _incidents(mid) if i["ended_at"] is not None]
        ), "incident did not close"
    return mid


def test_incidents_list_returns_newest_first(made):
    first = _make_incident(made, close=True)
    time.sleep(1.1)
    second = _make_incident(made)

    status, body = _call("GET", "/api/incidents")
    assert status == 200
    ids = [i["monitor_id"] for i in body]
    assert ids.index(second) < ids.index(first)
    started = [i["started_at"] for i in body]
    assert started == sorted(started, reverse=True)


def test_incidents_list_open_true_returns_only_open_ones(made):
    closed_mid = _make_incident(made, close=True)
    open_mid = _make_incident(made)

    status, body = _call("GET", "/api/incidents?open=true")
    assert status == 200
    assert all(i["ended_at"] is None for i in body)
    monitor_ids = {i["monitor_id"] for i in body}
    assert open_mid in monitor_ids
    assert closed_mid not in monitor_ids

    all_ids = {i["monitor_id"] for i in _call("GET", "/api/incidents")[1]}
    assert closed_mid in all_ids
