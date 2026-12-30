# Criterion (AC#6): ok sets up; two failed checks set down; one does not change state.

import pytest

from pulseboard.db import Repository


@pytest.fixture
def repo(tmp_path):
    return Repository(str(tmp_path / "pulseboard.db"))


@pytest.fixture
def monitor(repo):
    return repo.create_monitor("m", "http://example.invalid", 60, 10)


class _Clock:
    def __init__(self):
        self.n = 0

    def next(self):
        self.n += 1
        return f"2024-01-01T00:00:{self.n:02d}Z"


def _record(repo, monitor, clock, ok):
    repo.record_check(
        monitor["id"],
        at=clock.next(),
        ok=ok,
        status_code=200 if ok else None,
        duration_ms=5,
        error=None if ok else "boom",
    )


@pytest.fixture
def clock():
    return _Clock()


def _state(repo, monitor):
    return repo.get_monitor(monitor["id"])["state"]


def test_record_check_ok_sets_state_up(repo, monitor, clock):
    _record(repo, monitor, clock, True)
    assert _state(repo, monitor) == "up"


def test_record_check_two_consecutive_failures_sets_state_down(repo, monitor, clock):
    _record(repo, monitor, clock, False)
    _record(repo, monitor, clock, False)
    assert _state(repo, monitor) == "down"


def test_record_check_single_failure_after_up_keeps_state_up(repo, monitor, clock):
    _record(repo, monitor, clock, True)
    _record(repo, monitor, clock, False)
    assert _state(repo, monitor) == "up"


def test_record_check_ok_between_failures_does_not_set_down(repo, monitor, clock):
    _record(repo, monitor, clock, False)
    _record(repo, monitor, clock, True)
    _record(repo, monitor, clock, False)
    assert _state(repo, monitor) == "up"
