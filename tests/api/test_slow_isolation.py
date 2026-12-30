# AC#5: A slow address does not delay the checks of other monitors.
# (AC#4 gives the first check of a monitor within 2 seconds after it was added.)

import json
import os
import threading
import time
import urllib.error
import urllib.request
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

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
        with urllib.request.urlopen(req, timeout=15) as resp:
            raw = resp.read()
            return resp.status, (json.loads(raw) if raw else None)
    except urllib.error.HTTPError as exc:
        raw = exc.read()
        return exc.code, (json.loads(raw) if raw else None)


class _Server:
    def __init__(self, delay_seconds):
        release = self.release = threading.Event()

        class Handler(BaseHTTPRequestHandler):
            def do_GET(self):
                if delay_seconds:
                    release.wait(delay_seconds)
                try:
                    self.send_response(200)
                    self.send_header("Content-Length", "2")
                    self.end_headers()
                    self.wfile.write(b"ok")
                except OSError:
                    pass

            def log_message(self, *args):
                pass

        self.httpd = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.httpd.daemon_threads = True
        self.thread = threading.Thread(target=self.httpd.serve_forever, daemon=True)
        self.thread.start()
        self.url = f"http://127.0.0.1:{self.httpd.server_address[1]}/"

    def close(self):
        self.release.set()
        self.httpd.shutdown()
        self.httpd.server_close()


@pytest.fixture
def slow_server():
    server = _Server(delay_seconds=6)
    yield server
    server.close()


@pytest.fixture
def fast_server():
    server = _Server(delay_seconds=0)
    yield server
    server.close()


@pytest.fixture
def created_ids():
    ids = []
    yield ids
    for monitor_id in ids:
        _request("DELETE", f"/api/monitors/{monitor_id}")


def test_slow_target_does_not_delay_first_check_of_fast_monitor(
    slow_server, fast_server, created_ids
):
    suffix = uuid.uuid4().hex
    status, slow = _request(
        "POST",
        "/api/monitors",
        {
            "name": f"slow-{suffix}",
            "url": slow_server.url,
            "interval_seconds": 60,
            "timeout_seconds": 10,
        },
    )
    assert status == 201
    created_ids.append(slow["id"])

    status, fast = _request(
        "POST",
        "/api/monitors",
        {
            "name": f"fast-{suffix}",
            "url": fast_server.url,
            "interval_seconds": 60,
            "timeout_seconds": 10,
        },
    )
    assert status == 201
    created_ids.append(fast["id"])

    # The first check must arrive within 2 seconds after the monitor was added,
    # even though the slow monitor's check is still in flight (it takes 6 seconds).
    deadline = time.monotonic() + 3.0
    fast_checks = []
    while time.monotonic() < deadline:
        status, fast_checks = _request("GET", f"/api/monitors/{fast['id']}/checks")
        assert status == 200
        if fast_checks:
            break
        time.sleep(0.1)

    status, slow_checks = _request("GET", f"/api/monitors/{slow['id']}/checks")
    assert status == 200
    assert slow_checks == []
    assert len(fast_checks) >= 1
    assert fast_checks[0]["ok"] is True
    assert fast_checks[0]["status_code"] == 200
