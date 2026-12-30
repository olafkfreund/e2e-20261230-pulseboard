# Criterion (AC#4): check is one GET; ok for 200-399; redirects not followed.
# probe marks 200-399 ok; other statuses, timeouts and connection errors failed;
# redirects are not followed.
import asyncio

import httpx
import pytest

from pulseboard.checker import probe


class _FakeClient:
    def __init__(self, status=None, exc=None):
        self.status = status
        self.exc = exc
        self.calls = []

    async def get(self, url, **kwargs):
        self.calls.append((url, kwargs))
        if self.exc is not None:
            raise self.exc
        return httpx.Response(self.status, request=httpx.Request("GET", url))


def _run(client):
    return asyncio.run(probe("http://example.test", 5, client=client))


@pytest.mark.parametrize(
    "status",
    [200, 204, 301, 302, 399],
    ids=["200", "204", "301", "302", "399"],
)
def test_probe_status_200_to_399_is_ok(status):
    result = _run(_FakeClient(status=status))
    assert result.ok is True


@pytest.mark.parametrize(
    "status",
    [199, 400, 404, 500, 503],
    ids=["199", "400", "404", "500", "503"],
)
def test_probe_other_status_is_failed(status):
    result = _run(_FakeClient(status=status))
    assert result.ok is False


@pytest.mark.parametrize(
    "exc",
    [httpx.ReadTimeout("slow"), httpx.ConnectError("refused")],
    ids=["timeout", "connection-error"],
)
def test_probe_timeout_or_connection_error_is_failed(exc):
    result = _run(_FakeClient(exc=exc))
    assert result.ok is False


def test_probe_does_not_follow_redirects_and_issues_one_get():
    client = _FakeClient(status=302)
    _run(client)
    assert len(client.calls) == 1
    assert client.calls[0][1].get("follow_redirects") is False
