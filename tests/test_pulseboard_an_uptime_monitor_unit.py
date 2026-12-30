"""Unit tests: time helpers, schemas, repository and the HTTP checker."""

from __future__ import annotations

import asyncio
import re
from datetime import UTC, datetime, timedelta, timezone

import pytest
from pydantic import ValidationError

from pulseboard.checker import probe
from pulseboard.db import DuplicateNameError, Repository
from pulseboard.schemas import MonitorCreate
from pulseboard.timeutil import parse_iso, to_iso, utcnow_iso

ISO_RE = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z$")


# -- timeutil -----------------------------------------------------------------


def test_utcnow_iso_format():
    assert ISO_RE.match(utcnow_iso())


def test_to_iso_converts_to_utc_and_drops_microseconds():
    dt = datetime(2024, 3, 5, 14, 7, 9, 123456, tzinfo=timezone(timedelta(hours=2)))
    assert to_iso(dt) == "2024-03-05T12:07:09Z"


def test_to_iso_naive_treated_as_utc():
    assert to_iso(datetime(2024, 1, 2, 3, 4, 5)) == "2024-01-02T03:04:05Z"


def test_parse_iso_roundtrip():
    parsed = parse_iso("2024-01-02T03:04:05Z")
    assert parsed == datetime(2024, 1, 2, 3, 4, 5, tzinfo=UTC)
    assert to_iso(parsed) == "2024-01-02T03:04:05Z"


# -- schemas ------------------------------------------------------------------


def test_schema_defaults_and_strip():
    m = MonitorCreate(name="  Site  ", url=" https://example.com/x ")
    assert m.name == "Site"
    assert m.url == "https://example.com/x"
    assert m.interval_seconds == 60
    assert m.timeout_seconds == 5


@pytest.mark.parametrize("name", ["", "   ", "\t\n"])
def test_schema_rejects_empty_name(name):
    with pytest.raises(ValidationError):
        MonitorCreate(name=name, url="http://example.com")


@pytest.mark.parametrize("value", [1, 3600])
def test_schema_interval_bounds_accepted(value):
    assert MonitorCreate(name="a", url="http://x.io", interval_seconds=value).interval_seconds == value


@pytest.mark.parametrize("value", [0, -1, 3601, "60", 1.5])
def test_schema_interval_out_of_range_or_wrong_type(value):
    with pytest.raises(ValidationError):
        MonitorCreate(name="a", url="http://x.io", interval_seconds=value)


@pytest.mark.parametrize("value", [1, 30])
def test_schema_timeout_bounds_accepted(value):
    assert MonitorCreate(name="a", url="http://x.io", timeout_seconds=value).timeout_seconds == value


@pytest.mark.parametrize("value", [0, 31, -5, "5"])
def test_schema_timeout_out_of_range_or_wrong_type(value):
    with pytest.raises(ValidationError):
        MonitorCreate(name="a", url="http://x.io", timeout_seconds=value)


@pytest.mark.parametrize(
    "url", ["http://example.com", "https://example.com:8443/path?q=1", "http://127.0.0.1:8080/"]
)
def test_schema_accepts_http_urls(url):
    assert MonitorCreate(name="a", url=url).url == url


@pytest.mark.parametrize(
    "url",
    [
        "ftp://example.com",
        "example.com",
        "/relative/path",
        "http://",
        "javascript:alert(1)",
        "file:///etc/passwd",
        "",
        "http://example.com:notaport/",
    ],
)
def test_schema_rejects_bad_urls(url):
    with pytest.raises(ValidationError):
        MonitorCreate(name="a", url=url)


def test_schema_missing_fields():
    with pytest.raises(ValidationError):
        MonitorCreate(name="a")  # type: ignore[call-arg]
    with pytest.raises(ValidationError):
        MonitorCreate(url="http://x.io")  # type: ignore[call-arg]


# -- repository ---------------------------------------------------------------


def _mk(repo: Repository, name: str = "Site", url: str = "http://example.com") -> dict:
    return repo.create_monitor(name, url, 60, 5)


def test_create_monitor_defaults(repo):
    m = repo.create_monitor("  My Site ", "http://example.com", 30, 3)
    assert m["name"] == "My Site"
    assert m["interval_seconds"] == 30
    assert m["timeout_seconds"] == 3
    assert m["paused"] is False
    assert m["state"] == "unknown"
    assert m["last_checked_at"] is None
    assert repo.get_monitor(m["id"]) == m


@pytest.mark.parametrize("dup", ["site", "SITE", "  Site  ", " sItE"])
def test_duplicate_names_rejected(repo, dup):
    _mk(repo, "Site")
    with pytest.raises(DuplicateNameError):
        _mk(repo, dup)
    assert len(repo.list_monitors()) == 1


def test_list_sorted_by_name_ignoring_case(repo):
    for name in ["beta", "Alpha", "gamma", "Delta"]:
        _mk(repo, name)
    assert [m["name"] for m in repo.list_monitors()] == ["Alpha", "beta", "Delta", "gamma"]


def test_get_missing_monitor(repo):
    assert repo.get_monitor(999) is None
    assert repo.set_paused(999, True) is None
    assert repo.delete_monitor(999) is False


def test_pause_resume(repo):
    m = _mk(repo)
    assert repo.set_paused(m["id"], True)["paused"] is True
    assert repo.set_paused(m["id"], False)["paused"] is False


def _check(repo, mid, at, ok, status=None):
    return repo.record_check(
        mid, at, ok, status if status is not None else (200 if ok else 500), 10,
        None if ok else "HTTP 500",
    )


def test_state_ok_goes_up(repo):
    m = _mk(repo)
    c = _check(repo, m["id"], "2024-01-01T00:00:00Z", True)
    assert c["ok"] is True and c["status_code"] == 200
    m2 = repo.get_monitor(m["id"])
    assert m2["state"] == "up"
    assert m2["last_checked_at"] == "2024-01-01T00:00:00Z"


def test_single_failure_does_not_change_state(repo):
    m = _mk(repo)
    _check(repo, m["id"], "2024-01-01T00:00:00Z", False)
    m2 = repo.get_monitor(m["id"])
    assert m2["state"] == "unknown"
    assert m2["last_checked_at"] == "2024-01-01T00:00:00Z"
    assert repo.list_incidents() == []

    _check(repo, m["id"], "2024-01-01T00:01:00Z", True)
    _check(repo, m["id"], "2024-01-01T00:02:00Z", False)
    assert repo.get_monitor(m["id"])["state"] == "up"
    assert repo.list_incidents() == []


def test_two_failures_go_down_and_open_incident(repo):
    m = _mk(repo)
    _check(repo, m["id"], "2024-01-01T00:00:00Z", True)
    _check(repo, m["id"], "2024-01-01T00:01:00Z", False)
    _check(repo, m["id"], "2024-01-01T00:02:00Z", False)
    assert repo.get_monitor(m["id"])["state"] == "down"
    incidents = repo.list_incidents()
    assert len(incidents) == 1
    assert incidents[0]["monitor_id"] == m["id"]
    assert incidents[0]["started_at"] == "2024-01-01T00:01:00Z"
    assert incidents[0]["ended_at"] is None

    # further failures do not open a second incident
    _check(repo, m["id"], "2024-01-01T00:03:00Z", False)
    _check(repo, m["id"], "2024-01-01T00:04:00Z", False)
    assert len(repo.list_incidents()) == 1
    assert len(repo.list_incidents(open_only=True)) == 1

    # success closes it
    _check(repo, m["id"], "2024-01-01T00:05:00Z", True)
    assert repo.get_monitor(m["id"])["state"] == "up"
    closed = repo.list_incidents()
    assert len(closed) == 1
    assert closed[0]["ended_at"] == "2024-01-01T00:05:00Z"
    assert repo.list_incidents(open_only=True) == []


def test_unknown_to_down_on_first_two_failures(repo):
    m = _mk(repo)
    _check(repo, m["id"], "2024-01-01T00:00:00Z", False)
    _check(repo, m["id"], "2024-01-01T00:01:00Z", False)
    assert repo.get_monitor(m["id"])["state"] == "down"
    assert repo.list_incidents()[0]["started_at"] == "2024-01-01T00:00:00Z"


def test_record_check_for_missing_monitor(repo):
    assert _check(repo, 12345, "2024-01-01T00:00:00Z", True) is None


def test_checks_newest_first_and_limit(repo):
    m = _mk(repo)
    other = _mk(repo, "Other")
    for i in range(60):
        _check(repo, m["id"], f"2024-01-01T00:{i:02d}:00Z", True)
    _check(repo, other["id"], "2024-01-02T00:00:00Z", True)

    checks = repo.list_checks(m["id"])
    assert len(checks) == 50
    assert checks[0]["at"] == "2024-01-01T00:59:00Z"
    assert [c["id"] for c in checks] == sorted((c["id"] for c in checks), reverse=True)
    assert all(c["monitor_id"] == m["id"] for c in checks)

    five = repo.list_checks(m["id"], limit=5)
    assert [c["at"] for c in five] == [f"2024-01-01T00:{i:02d}:00Z" for i in range(59, 54, -1)]
    assert repo.list_checks(9999) == []


def test_check_fields_stored(repo):
    m = _mk(repo)
    c = repo.record_check(m["id"], "2024-01-01T00:00:00Z", False, None, 5000, "timeout after 5s")
    assert c == {
        "id": c["id"],
        "monitor_id": m["id"],
        "at": "2024-01-01T00:00:00Z",
        "ok": False,
        "status_code": None,
        "duration_ms": 5000,
        "error": "timeout after 5s",
    }


def test_incidents_newest_first_and_open_filter(repo):
    a = _mk(repo, "A")
    b = _mk(repo, "B")
    # A: incident from 01:00, closed at 03:00
    _check(repo, a["id"], "2024-01-01T01:00:00Z", False)
    _check(repo, a["id"], "2024-01-01T02:00:00Z", False)
    _check(repo, a["id"], "2024-01-01T03:00:00Z", True)
    # B: incident from 04:00, open
    _check(repo, b["id"], "2024-01-01T04:00:00Z", False)
    _check(repo, b["id"], "2024-01-01T05:00:00Z", False)
    # A: second incident from 06:00, open
    _check(repo, a["id"], "2024-01-01T06:00:00Z", False)
    _check(repo, a["id"], "2024-01-01T07:00:00Z", False)

    all_inc = repo.list_incidents()
    assert [(i["monitor_id"], i["started_at"]) for i in all_inc] == [
        (a["id"], "2024-01-01T06:00:00Z"),
        (b["id"], "2024-01-01T04:00:00Z"),
        (a["id"], "2024-01-01T01:00:00Z"),
    ]
    open_inc = repo.list_incidents(open_only=True)
    assert [i["started_at"] for i in open_inc] == ["2024-01-01T06:00:00Z", "2024-01-01T04:00:00Z"]
    assert all(i["ended_at"] is None for i in open_inc)


def test_summary_counts_paused_only_as_paused(repo):
    assert repo.summary() == {"total": 0, "up": 0, "down": 0, "unknown": 0, "paused": 0}
    up = _mk(repo, "up")
    down = _mk(repo, "down")
    _mk(repo, "unknown")
    paused_up = _mk(repo, "paused-up")
    paused_down = _mk(repo, "paused-down")
    _check(repo, up["id"], "2024-01-01T00:00:00Z", True)
    _check(repo, paused_up["id"], "2024-01-01T00:00:00Z", True)
    for mid in (down["id"], paused_down["id"]):
        _check(repo, mid, "2024-01-01T00:00:00Z", False)
        _check(repo, mid, "2024-01-01T00:01:00Z", False)
    repo.set_paused(paused_up["id"], True)
    repo.set_paused(paused_down["id"], True)

    s = repo.summary()
    assert s == {"total": 5, "up": 1, "down": 1, "unknown": 1, "paused": 2}
    assert s["up"] + s["down"] + s["unknown"] + s["paused"] == s["total"]
    # pausing does not alter the stored state
    assert repo.get_monitor(paused_down["id"])["state"] == "down"


def test_delete_cascades_checks_and_incidents(repo):
    m = _mk(repo)
    keep = _mk(repo, "Keep")
    _check(repo, m["id"], "2024-01-01T00:00:00Z", False)
    _check(repo, m["id"], "2024-01-01T00:01:00Z", False)
    _check(repo, keep["id"], "2024-01-01T00:00:00Z", False)
    _check(repo, keep["id"], "2024-01-01T00:01:00Z", False)
    assert len(repo.list_incidents()) == 2

    assert repo.delete_monitor(m["id"]) is True
    assert repo.get_monitor(m["id"]) is None
    assert repo.list_checks(m["id"]) == []
    remaining = repo.list_incidents()
    assert [i["monitor_id"] for i in remaining] == [keep["id"]]
    assert len(repo.list_checks(keep["id"])) == 2
    # name can be reused after delete
    assert _mk(repo, "site")["name"] == "site"


def test_persistence_across_reopen(db_path):
    first = Repository(db_path)
    m = first.create_monitor("Persist", "http://example.com", 15, 2)
    first.record_check(m["id"], "2024-01-01T00:00:00Z", False, 500, 3, "HTTP 500")
    first.record_check(m["id"], "2024-01-01T00:01:00Z", False, 500, 3, "HTTP 500")
    first.set_paused(m["id"], True)
    first.close()

    second = Repository(db_path)
    try:
        again = second.get_monitor(m["id"])
        assert again["name"] == "Persist"
        assert again["interval_seconds"] == 15
        assert again["timeout_seconds"] == 2
        assert again["paused"] is True
        assert again["state"] == "down"
        assert again["last_checked_at"] == "2024-01-01T00:01:00Z"
        assert len(second.list_checks(m["id"])) == 2
        assert len(second.list_incidents(open_only=True)) == 1
        with pytest.raises(DuplicateNameError):
            second.create_monitor("persist", "http://example.com", 60, 5)
        # incident logic continues from persisted history
        second.record_check(m["id"], "2024-01-01T00:02:00Z", True, 200, 3, None)
        assert second.list_incidents(open_only=True) == []
    finally:
        second.close()


# -- checker ------------------------------------------------------------------


def _probe(url: str, timeout: float = 5):
    return asyncio.run(probe(url, timeout))


def test_probe_200_ok(target_server):
    r = _probe(target_server.url("/ok"))
    assert r.ok is True
    assert r.status_code == 200
    assert r.error is None
    assert r.duration_ms >= 0
    assert ISO_RE.match(r.at)


def test_probe_302_ok_and_not_followed(target_server):
    r = _probe(target_server.url("/redirect"))
    assert r.ok is True
    assert r.status_code == 302
    assert r.error is None
    assert target_server.hit_count("/redirect") == 1
    assert target_server.hit_count("/nowhere") == 0


def test_probe_500_fail(target_server):
    r = _probe(target_server.url("/fail"))
    assert r.ok is False
    assert r.status_code == 500
    assert r.error and "500" in r.error


def test_probe_404_fail(target_server):
    r = _probe(target_server.url("/missing"))
    assert r.ok is False
    assert r.status_code == 404


def test_probe_toggle(target_server):
    assert _probe(target_server.url("/toggle")).ok is True
    target_server.set_toggle(False)
    assert _probe(target_server.url("/toggle")).ok is False
    target_server.set_toggle(True)
    assert _probe(target_server.url("/toggle")).ok is True


def test_probe_timeout_fail(target_server):
    r = _probe(target_server.url("/slow?s=3"), timeout=1)
    assert r.ok is False
    assert r.status_code is None
    assert r.error and "timeout" in r.error.lower()
    assert 900 <= r.duration_ms < 2900


def test_probe_connection_refused(closed_port_url):
    r = _probe(closed_port_url, timeout=2)
    assert r.ok is False
    assert r.status_code is None
    assert r.error
