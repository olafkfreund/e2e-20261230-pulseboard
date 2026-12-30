# Criterion (AC#2): MonitorCreate takes name, url and optional interval_seconds
# (1 to 3600, default 60) and timeout_seconds (1 to 30, default 5). An empty
# name, a number outside its range, or a url that is not an absolute http or
# https address is rejected (422 at the API, ValidationError in the schema).
import pytest
from pydantic import ValidationError

from pulseboard.schemas import MonitorCreate

VALID_URL = "http://example.com"


def test_monitor_create_defaults_applied_when_optional_fields_missing():
    m = MonitorCreate(name="site", url=VALID_URL)
    assert m.interval_seconds == 60
    assert m.timeout_seconds == 5


def test_monitor_create_defaults_timeout_is_five():
    m = MonitorCreate(name="site", url=VALID_URL)
    assert m.timeout_seconds == 5


@pytest.mark.parametrize("interval", [1, 3600], ids=["min", "max"])
def test_monitor_create_interval_boundaries_accepted(interval):
    m = MonitorCreate(name="site", url=VALID_URL, interval_seconds=interval)
    assert m.interval_seconds == interval


@pytest.mark.parametrize("timeout", [1, 30], ids=["min", "max"])
def test_monitor_create_timeout_boundaries_accepted(timeout):
    m = MonitorCreate(name="site", url=VALID_URL, timeout_seconds=timeout)
    assert m.timeout_seconds == timeout


@pytest.mark.parametrize("interval", [0, 3601, -1], ids=["zero", "3601", "negative"])
def test_monitor_create_interval_out_of_range_rejected(interval):
    with pytest.raises(ValidationError):
        MonitorCreate(name="site", url=VALID_URL, interval_seconds=interval)


@pytest.mark.parametrize("timeout", [0, 31, -1], ids=["zero", "31", "negative"])
def test_monitor_create_timeout_out_of_range_rejected(timeout):
    with pytest.raises(ValidationError):
        MonitorCreate(name="site", url=VALID_URL, timeout_seconds=timeout)


def test_monitor_create_empty_name_rejected():
    with pytest.raises(ValidationError):
        MonitorCreate(name="", url=VALID_URL)


@pytest.mark.parametrize(
    "url",
    [
        "ftp://example.com",
        "example.com",
        "/relative/path",
        "javascript:alert(1)",
        "file:///etc/passwd",
        "",
    ],
    ids=["ftp", "no-scheme", "relative", "javascript", "file", "empty"],
)
def test_monitor_create_non_http_url_rejected(url):
    with pytest.raises(ValidationError):
        MonitorCreate(name="site", url=url)


@pytest.mark.parametrize(
    "url",
    ["http://example.com", "https://example.com/path?x=1", "http://127.0.0.1:8080"],
    ids=["http", "https", "private-host"],
)
def test_monitor_create_http_and_https_urls_accepted(url):
    m = MonitorCreate(name="site", url=url)
    assert m.url == url
