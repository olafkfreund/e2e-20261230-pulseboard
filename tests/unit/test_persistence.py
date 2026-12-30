# Criterion (AC#11): data persists; open incident stays open, no second one.
# Reopening the same DB file must keep stored data, and an open incident must
# remain open after restart without a second incident being created.

import pytest

from pulseboard.db import Repository


@pytest.fixture
def db_path(tmp_path):
    return str(tmp_path / "pulseboard.db")


def test_persistence_reopen_same_file_keeps_monitor(db_path):
    repo = Repository(db_path)
    monitor = repo.create_monitor(
        name="persist-me", url="http://example.com", interval=60, timeout=10
    )
    repo.close()

    repo2 = Repository(db_path)
    monitors = repo2.list_monitors()
    repo2.close()
    names = [m["name"] for m in monitors]
    assert names == ["persist-me"]
    assert monitor is not None


def test_persistence_reopen_open_incident_stays_open_single(db_path):
    repo = Repository(db_path)
    monitor = repo.create_monitor(
        name="down-site", url="http://example.com", interval=60, timeout=10
    )
    monitor_id = monitor["id"]
    repo.record_check(monitor_id, "2026-01-01T00:00:00Z", False, None, 5, "boom")
    repo.record_check(monitor_id, "2026-01-01T00:01:00Z", False, None, 5, "boom")
    repo.close()

    repo2 = Repository(db_path)
    incidents = repo2.list_incidents()
    repo2.close()
    assert len(incidents) == 1

    open_incidents = [i for i in incidents if i["ended_at"] is None]
    assert len(open_incidents) == 1
