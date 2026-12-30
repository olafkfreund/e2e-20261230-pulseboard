"""Shared pytest fixtures: temporary database, app client and a local HTTP target."""

from __future__ import annotations

import socket
import threading
import time
from collections.abc import Callable, Iterator
from dataclasses import dataclass, field
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

import pytest
from fastapi.testclient import TestClient

from pulseboard.app import create_app
from pulseboard.db import Repository


def wait_until(predicate: Callable[[], object], timeout: float = 5.0, interval: float = 0.05):
    """Poll ``predicate`` until it returns a truthy value or ``timeout`` elapses.

    Returns the truthy value; raises AssertionError on timeout.
    """
    deadline = time.monotonic() + timeout
    while True:
        value = predicate()
        if value:
            return value
        if time.monotonic() >= deadline:
            raise AssertionError(f"condition not met within {timeout}s")
        time.sleep(interval)


@dataclass
class TargetServer:
    """A local threaded HTTP server used as a monitoring target.

    Paths:
      /ok        -> 200
      /fail      -> 500
      /redirect  -> 302 Location: /nowhere
      /slow      -> sleeps ``?s=N`` seconds (default ``slow_seconds``) then 200
      /toggle    -> 200 or 500 depending on ``set_toggle``/``toggles``
      /toggle/<name> -> independent toggles keyed by name
    """

    host: str
    port: int
    slow_seconds: float = 3.0
    toggles: dict[str, bool] = field(default_factory=dict)
    hits: dict[str, int] = field(default_factory=dict)
    lock: threading.Lock = field(default_factory=threading.Lock)

    @property
    def base_url(self) -> str:
        return f"http://{self.host}:{self.port}"

    def url(self, path: str) -> str:
        if not path.startswith("/"):
            path = "/" + path
        return self.base_url + path

    def set_toggle(self, ok: bool, name: str = "toggle") -> None:
        with self.lock:
            self.toggles[name] = ok

    def hit_count(self, path: str) -> int:
        with self.lock:
            return self.hits.get(path, 0)


def _make_handler(target: TargetServer) -> type[BaseHTTPRequestHandler]:
    class Handler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def log_message(self, format: str, *args: object) -> None:
            return  # keep test output quiet

        def _send(self, status: int, body: bytes = b"", headers: dict[str, str] | None = None):
            self.send_response(status)
            for key, value in (headers or {}).items():
                self.send_header(key, value)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Content-Type", "text/plain")
            self.end_headers()
            if body and self.command != "HEAD":
                try:
                    self.wfile.write(body)
                except (BrokenPipeError, ConnectionResetError):
                    pass

        def do_GET(self) -> None:
            parts = urlsplit(self.path)
            path = parts.path
            with target.lock:
                target.hits[path] = target.hits.get(path, 0) + 1
            if path == "/ok":
                self._send(200, b"ok")
            elif path == "/fail":
                self._send(500, b"fail")
            elif path == "/redirect":
                self._send(302, b"", {"Location": "/nowhere"})
            elif path == "/slow":
                query = parse_qs(parts.query)
                try:
                    seconds = float(query.get("s", [target.slow_seconds])[0])
                except ValueError:
                    seconds = target.slow_seconds
                time.sleep(seconds)
                self._send(200, b"slow")
            elif path == "/toggle" or path.startswith("/toggle/"):
                name = path[1:].split("/", 1)[1] if "/" in path[1:] else "toggle"
                with target.lock:
                    ok = target.toggles.get(name, True)
                self._send(200 if ok else 500, b"ok" if ok else b"fail")
            else:
                self._send(404, b"not found")

        do_HEAD = do_GET

    return Handler


@pytest.fixture
def target_server() -> Iterator[TargetServer]:
    target = TargetServer(host="127.0.0.1", port=0)
    server = ThreadingHTTPServer(("127.0.0.1", 0), _make_handler(target))
    server.daemon_threads = True
    target.port = server.server_address[1]
    thread = threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.05})
    thread.daemon = True
    thread.start()
    try:
        yield target
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)


@pytest.fixture
def closed_port_url() -> str:
    """URL of a local port with nothing listening (connection refused)."""
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    return f"http://127.0.0.1:{port}/"


@pytest.fixture
def db_path(tmp_path: Path) -> str:
    return str(tmp_path / "data" / "pulseboard.db")


@pytest.fixture
def repo(db_path: str) -> Iterator[Repository]:
    repository = Repository(db_path)
    try:
        yield repository
    finally:
        repository.close()


@pytest.fixture
def app_factory(db_path: str) -> Iterator[Callable[..., TestClient]]:
    """Build TestClients (lifespan entered) for the temp database; closed on teardown."""
    clients: list[TestClient] = []

    def make(**kwargs: object) -> TestClient:
        kwargs.setdefault("scheduler_tick", 0.05)
        client = TestClient(create_app(db_path, **kwargs))  # type: ignore[arg-type]
        client.__enter__()
        clients.append(client)
        return client

    try:
        yield make
    finally:
        for client in reversed(clients):
            client.__exit__(None, None, None)


@pytest.fixture
def client(app_factory: Callable[..., TestClient]) -> TestClient:
    """App client with the scheduler running."""
    return app_factory()


@pytest.fixture
def client_no_scheduler(app_factory: Callable[..., TestClient]) -> TestClient:
    """App client with the scheduler disabled (pure API tests)."""
    return app_factory(start_scheduler=False)
