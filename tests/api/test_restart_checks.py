# Criterion (AC#11): Monitors, checks and incidents are still there after the
# service is stopped and started again with the same database file, and the
# checks go on by themselves. An incident that was open stays open until the
# next ok check, and no second one opens.
import json
import os
import socket
import subprocess
import sys
import time
import urllib.error
import urllib.request
import uuid

import pytest


def _free_port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def _call(method, url, body=None):
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(
        url, data=data, method=method, headers={"Content-Type": "application/json"}
    )
    try:
        with urllib.request.urlopen(req, timeout=10) as resp:
            raw = resp.read()
            return resp.status, (json.loads(raw) if raw else None)
    except urllib.error.HTTPError as exc:
        raw = exc.read()
        return exc.code, (json.loads(raw) if raw else None)


def _wait_until(predicate, seconds):
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        value = predicate()
        if value:
            return value
        time.sleep(0.2)
    return predicate()


class _Service:
    def __init__(self, db_path):
        self.db_path = str(db_path)
        self.port = _free_port()
        self.base = f"http://127.0.0.1:{self.port}"
        self.proc = None

    def start(self):
        self.port = _free_port()
        self.base = f"http://127.0.0.1:{self.port}"
        self.proc = subprocess.Popen(
            [
                sys.executable, "-m", "pulseboard",
                "--host", "127.0.0.1",
                "--port", str(self.port),
                "--db", self.db_path,
            ],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )

        def healthy():
            try:
                return _call("GET", f"{self.base}/health")[0] == 200
            except (urllib.error.URLError, ConnectionError, OSError):
                return False

        assert _wait_until(healthy, 20), "service did not start"

    def stop(self):
        if self.proc is not None and self.proc.poll() is None:
            self.proc.terminate()
            try:
                self.proc.wait(timeout=10)
            except subprocess.TimeoutExpired:
                self.proc.kill()
                self.proc.wait()
        self.proc = None


@pytest.fixture
def service(tmp_path):
    svc = _Service(tmp_path / "restart.db")
    yield svc
    svc.stop()


def test_checks_continue_by_themselves_after_restart_with_same_database(service):
    target = os.environ["TFACTORY_TARGET_URL"].rstrip("/")
    name = f"restart-{uuid.uuid4().hex}"

    service.start()
    status, monitor = _call(
        "POST",
        f"{service.base}/api/monitors",
        {"name": name, "url": f"{target}/health", "interval_seconds": 1},
    )
    assert status == 201
    mid = monitor["id"]

    def first_checks():
        return _call("GET", f"{service.base}/api/monitors/{mid}/checks")[1]

    assert _wait_until(first_checks, 10), "no check happened before restart"
    service.stop()

    service.start()
    status, again = _call("GET", f"{service.base}/api/monitors/{mid}")
    assert status == 200
    assert again["name"] == name

    status, before = _call("GET", f"{service.base}/api/monitors/{mid}/checks")
    assert status == 200
    ids_before = {c["id"] for c in before}
    assert ids_before

    # No request touches the monitor from here on; new checks must appear alone.
    def new_check_arrived():
        _, checks = _call("GET", f"{service.base}/api/monitors/{mid}/checks")
        return any(c["id"] not in ids_before for c in checks)

    assert _wait_until(new_check_arrived, 10)


def test_open_incident_stays_single_and_open_after_restart(service):
    name = f"restart-down-{uuid.uuid4().hex}"
    # Nothing listens on port 1, so every check fails.
    service.start()
    status, monitor = _call(
        "POST",
        f"{service.base}/api/monitors",
        {
            "name": name,
            "url": "http://127.0.0.1:1/",
            "interval_seconds": 1,
            "timeout_seconds": 1,
        },
    )
    assert status == 201
    mid = monitor["id"]

    def open_incidents():
        _, incidents = _call("GET", f"{service.base}/api/incidents?open=true")
        return [i for i in incidents if i["monitor_id"] == mid]

    assert _wait_until(open_incidents, 15), "incident did not open"
    started_at = open_incidents()[0]["started_at"]
    service.stop()

    service.start()
    # Let several more failed checks run after the restart.
    _, before = _call("GET", f"{service.base}/api/monitors/{mid}/checks")
    ids_before = {c["id"] for c in before}

    def more_checks():
        _, checks = _call("GET", f"{service.base}/api/monitors/{mid}/checks")
        return len([c for c in checks if c["id"] not in ids_before]) >= 2

    assert _wait_until(more_checks, 15)

    _, incidents = _call("GET", f"{service.base}/api/incidents")
    mine = [i for i in incidents if i["monitor_id"] == mid]
    assert len(mine) == 1
    assert mine[0]["started_at"] == started_at
    assert mine[0]["ended_at"] is None
