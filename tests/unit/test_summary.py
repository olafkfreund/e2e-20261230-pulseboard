# Criterion (AC#10): paused counts only as paused; the four numbers
# (up + down + unknown + paused) add up to total.
import pytest

from pulseboard.db import Repository


@pytest.fixture
def repo(tmp_path):
    return Repository(str(tmp_path / "pulseboard.db"))


def _check(repo, monitor_id, ok, at):
    repo.record_check(
        monitor_id,
        at=at,
        ok=ok,
        status_code=200 if ok else None,
        duration_ms=5,
        error=None if ok else "boom",
    )


def _add(repo, name, status=None, paused=False):
    monitor = repo.create_monitor(
        name=name, url=f"http://example.com/{name}", interval=60, timeout=10
    )
    monitor_id = monitor["id"]
    if status == "up":
        _check(repo, monitor_id, True, "2026-01-01T00:00:00Z")
    elif status == "down":
        _check(repo, monitor_id, False, "2026-01-01T00:00:00Z")
        _check(repo, monitor_id, False, "2026-01-01T00:01:00Z")
    if paused:
        repo.set_paused(monitor_id, True)
    return monitor_id


def test_summary_paused_monitor_counts_only_as_paused(repo):
    _add(repo, "a", status="up", paused=True)
    _add(repo, "b", status="down", paused=True)
    _add(repo, "c", status="up")
    summary = repo.summary()
    assert summary["paused"] == 2
    assert summary["up"] == 1
    assert summary["down"] == 0


def test_summary_four_counts_add_up_to_total(repo):
    _add(repo, "a", status="up")
    _add(repo, "b", status="down")
    _add(repo, "c")
    _add(repo, "d", status="up", paused=True)
    summary = repo.summary()
    assert summary["total"] == 4
    assert (
        summary["up"] + summary["down"] + summary["unknown"] + summary["paused"]
        == summary["total"]
    )
