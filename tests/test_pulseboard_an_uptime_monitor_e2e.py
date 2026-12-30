"""End-to-end tests: the real ``python -m pulseboard`` process over HTTP."""

from __future__ import annotations

import os
import re
import socket
import subprocess
import sys
import time
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import httpx
import pytest
from conftest import TargetServer, wait_until

REPO_ROOT = Path(__file__).resolve().parent.parent
STARTUP_TIMEOUT = 20.0


def _free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


def _non_loopback_ip() -> str | None:
    """Best-effort discovery of a local, non-loopback IPv4 address."""
    candidates: list[str] = []
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
            sock.connect(("192.0.2.1", 9))  # TEST-NET-1; UDP connect sends no packets
            candidates.append(sock.getsockname()[0])
    except OSError:
        pass
    try:
        candidates.extend(socket.gethostbyname_ex(socket.gethostname())[2])
    except OSError:
        pass
    for ip in candidates:
        if ip and not ip.startswith("127.") and ip != "0.0.0.0":
            return ip
    return None


@dataclass
class ServerProcess:
    proc: subprocess.Popen[bytes]
    port: int
    db: Path
    log: Path

    @property
    def base_url(self) -> str:
        return f"http://127.0.0.1:{self.port}"

    def client(self) -> httpx.Client:
        return httpx.Client(base_url=self.base_url, timeout=5.0)

    def output(self) -> str:
        try:
            return self.log.read_text(errors="replace")
        except OSError:
            return ""

    def stop(self) -> None:
        if self.proc.poll() is None:
            self.proc.terminate()
            try:
                self.proc.wait(timeout=10)
            except subprocess.TimeoutExpired:
                self.proc.kill()
                self.proc.wait(timeout=10)


def _wait_healthy(server: ServerProcess) -> None:
    deadline = time.monotonic() + STARTUP_TIMEOUT
    while time.monotonic() < deadline:
        if server.proc.poll() is not None:
            raise AssertionError(f"server exited with {server.proc.returncode}:\n{server.output()}")
        try:
            response = httpx.get(server.base_url + "/health", timeout=1.0)
            if response.status_code == 200 and response.json() == {"status": "ok"}:
                return
        except httpx.HTTPError:
            pass
        time.sleep(0.1)
    raise AssertionError(f"server not healthy within {STARTUP_TIMEOUT}s:\n{server.output()}")


@pytest.fixture
def start_server(tmp_path: Path) -> Iterator[Callable[..., ServerProcess]]:
    """Start ``python -m pulseboard`` subprocesses; always terminated on teardown."""
    servers: list[ServerProcess] = []

    def start(db: Path, port: int | None = None, host: str | None = None) -> ServerProcess:
        port = port or _free_port()
        args = [sys.executable, "-m", "pulseboard", "--port", str(port), "--db", str(db)]
        if host is not None:
            args += ["--host", host]
        log = tmp_path / f"server-{len(servers)}.log"
        env = dict(os.environ)
        env["PYTHONPATH"] = os.pathsep.join(
            p for p in (str(REPO_ROOT), env.get("PYTHONPATH", "")) if p
        )
        with log.open("wb") as log_file:
            proc = subprocess.Popen(
                args, cwd=tmp_path, env=env, stdout=log_file, stderr=subprocess.STDOUT
            )
        server = ServerProcess(proc=proc, port=port, db=db, log=log)
        servers.append(server)
        _wait_healthy(server)
        return server

    try:
        yield start
    finally:
        for server in reversed(servers):
            server.stop()


def _create(client: httpx.Client, name: str, url: str, **extra: Any) -> dict[str, Any]:
    response = client.post("/api/monitors", json={"name": name, "url": url, **extra})
    assert response.status_code == 201, response.text
    return response.json()


def _get(client: httpx.Client, path: str, **params: Any) -> Any:
    response = client.get(path, params=params)
    assert response.status_code == 200, response.text
    return response.json()


def _open_incidents(client: httpx.Client, monitor_id: int) -> list[dict[str, Any]]:
    incidents = _get(client, "/api/incidents", open="true")
    return [i for i in incidents if i["monitor_id"] == monitor_id]


# -- startup & binding ------------------------------------------------------------


def test_default_host_binds_loopback_only(start_server, tmp_path: Path) -> None:
    server = start_server(tmp_path / "pb.db")

    with socket.create_connection(("127.0.0.1", server.port), timeout=2):
        pass

    ip = _non_loopback_ip()
    if ip is None:
        pytest.skip("no non-loopback local IPv4 address available")
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.settimeout(2)
        result = sock.connect_ex((ip, server.port))
    assert result != 0, f"server unexpectedly reachable on non-loopback address {ip}"


def test_db_file_created_when_missing(start_server, tmp_path: Path) -> None:
    db = tmp_path / "fresh.db"
    assert not db.exists()
    server = start_server(db)
    assert db.exists()
    with server.client() as client:
        assert _get(client, "/api/monitors") == []


# -- web UI -----------------------------------------------------------------------


def test_index_and_static_assets(start_server, tmp_path: Path) -> None:
    server = start_server(tmp_path / "pb.db")
    with server.client() as client:
        index = client.get("/")
        assert index.status_code == 200
        assert "text/html" in index.headers["content-type"]
        html = index.text
        assert "/static/app.js" in html

        assets = set(re.findall(r'(?:src|href)="(/static/[^"]+)"', html))
        assert "/static/app.js" in assets
        for asset in assets:
            response = client.get(asset)
            assert response.status_code == 200, asset
            assert response.content, asset

        js = client.get("/static/app.js").text
        assert "innerHTML" not in js
        assert "setInterval" in js

        intervals = re.findall(r"setInterval\(\s*[^,]+,\s*([A-Za-z_$][\w$]*|\d+)\s*\)", js)
        assert intervals, "no setInterval(fn, delay) call found"
        for delay in intervals:
            if delay.isdigit():
                value = int(delay)
            else:
                match = re.search(rf"\b{re.escape(delay)}\s*=\s*(\d+)", js)
                assert match, f"cannot resolve setInterval delay {delay}"
                value = int(match.group(1))
            assert 0 < value <= 5000, f"refresh interval {value}ms exceeds 5000ms"


# -- restart persistence ----------------------------------------------------------


def test_restart_persistence(start_server, tmp_path: Path, target_server: TargetServer) -> None:
    db = tmp_path / "persist" / "pb.db"
    target_server.set_toggle(False, name="e2e")
    failing_url = target_server.url("/toggle/e2e")
    ok_url = target_server.url("/ok")

    first = start_server(db)
    with first.client() as client:
        bad = _create(client, "Flaky", failing_url, interval_seconds=1, timeout_seconds=2)
        good = _create(client, "Healthy", ok_url, interval_seconds=1, timeout_seconds=2)

        wait_until(
            lambda: _get(client, f"/api/monitors/{bad['id']}")["state"] == "down", timeout=15
        )
        wait_until(lambda: _get(client, f"/api/monitors/{good['id']}")["state"] == "up", timeout=15)
        assert len(_open_incidents(client, bad["id"])) == 1
        incident_before = _open_incidents(client, bad["id"])[0]
        checks_before = len(_get(client, f"/api/monitors/{bad['id']}/checks", limit=100))
        good_checks_before = len(_get(client, f"/api/monitors/{good['id']}/checks", limit=100))
        assert checks_before >= 2

    first.stop()
    assert first.proc.returncode is not None

    second = start_server(db)
    with second.client() as client:
        monitors = {m["id"]: m for m in _get(client, "/api/monitors")}
        assert set(monitors) == {bad["id"], good["id"]}
        assert monitors[bad["id"]]["name"] == "Flaky"
        assert monitors[bad["id"]]["state"] == "down"
        assert monitors[good["id"]]["state"] == "up"

        persisted = _get(client, f"/api/monitors/{bad['id']}/checks", limit=100)
        assert len(persisted) >= checks_before
        open_now = _open_incidents(client, bad["id"])
        assert len(open_now) == 1
        assert open_now[0]["id"] == incident_before["id"]

        # Checks continue by themselves after restart, without any API nudge.
        wait_until(
            lambda: (
                len(_get(client, f"/api/monitors/{bad['id']}/checks", limit=100))
                >= checks_before + 2
            ),
            timeout=15,
        )
        wait_until(
            lambda: (
                len(_get(client, f"/api/monitors/{good['id']}/checks", limit=100))
                >= good_checks_before + 2
            ),
            timeout=15,
        )
        # Still failing: still exactly one open incident (no duplicates).
        open_now = _open_incidents(client, bad["id"])
        assert len(open_now) == 1
        assert open_now[0]["id"] == incident_before["id"]

        # Target recovers -> the incident is closed and the monitor goes up.
        target_server.set_toggle(True, name="e2e")
        wait_until(lambda: _get(client, f"/api/monitors/{bad['id']}")["state"] == "up", timeout=15)
        assert _open_incidents(client, bad["id"]) == []
        incidents = [i for i in _get(client, "/api/incidents") if i["monitor_id"] == bad["id"]]
        assert len(incidents) == 1
        assert incidents[0]["id"] == incident_before["id"]
        assert incidents[0]["ended_at"] is not None
