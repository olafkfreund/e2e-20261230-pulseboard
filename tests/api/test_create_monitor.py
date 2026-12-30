# Criterion (AC#2): POST /api/monitors validation, defaults, 409 and 422.
# POST /api/monitors returns 201 with defaults, 409 on duplicate name
# ignoring case/spaces, and 422 on invalid input.
import json
import os
import urllib.error
import urllib.request
import uuid

import pytest


def _post(payload):
    base_url = os.environ["TFACTORY_TARGET_URL"]
    data = json.dumps(payload).encode()
    req = urllib.request.Request(
        f"{base_url}/api/monitors",
        data=data,
        method="POST",
        headers={"Content-Type": "application/json"},
    )
    try:
        with urllib.request.urlopen(req, timeout=10) as resp:
            body = resp.read()
            return resp.status, (json.loads(body) if body else None)
    except urllib.error.HTTPError as exc:
        body = exc.read()
        try:
            parsed = json.loads(body) if body else None
        except ValueError:
            parsed = None
        return exc.code, parsed


def _unique_name():
    return f"mon-{uuid.uuid4().hex}"


def test_create_monitor_valid_payload_returns_201_with_name():
    name = _unique_name()
    status, body = _post({"name": name, "url": "http://example.com"})
    assert status == 201
    assert body["name"] == name


def test_create_monitor_defaults_applied_returns_201_with_id():
    status, body = _post({"name": _unique_name(), "url": "http://example.com"})
    assert status == 201
    assert "id" in body


def test_create_monitor_duplicate_name_returns_409():
    name = _unique_name()
    first_status, _ = _post({"name": name, "url": "http://example.com"})
    assert first_status == 201
    status, _ = _post({"name": name, "url": "http://example.com"})
    assert status == 409


def test_create_monitor_duplicate_name_ignoring_case_and_spaces_returns_409():
    name = _unique_name()
    first_status, _ = _post({"name": name, "url": "http://example.com"})
    assert first_status == 201
    status, _ = _post({"name": f"  {name.upper()}  ", "url": "http://example.com"})
    assert status == 409


@pytest.mark.parametrize(
    "payload",
    [
        {},
        {"name": "", "url": "http://example.com"},
        {"name": "   ", "url": "http://example.com"},
        {"name": 123, "url": "http://example.com"},
    ],
    ids=["empty-body", "empty-name", "blank-name", "non-string-name"],
)
def test_create_monitor_invalid_input_returns_422(payload):
    status, _ = _post(payload)
    assert status == 422
