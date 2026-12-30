# Criterion (AC#10): GET /api/summary shape — returns the five integer fields.
# Target: pulseboard/app.py::create_app
import json
import os
import urllib.request


def _get(path):
    base_url = os.environ["TFACTORY_TARGET_URL"]
    with urllib.request.urlopen(f"{base_url}{path}", timeout=10) as resp:
        return resp.status, resp.headers, json.loads(resp.read().decode())


def test_summary_get_returns_200_json_object():
    status, headers, body = _get("/api/summary")
    assert status == 200
    assert "application/json" in headers.get("Content-Type", "")
    assert isinstance(body, dict)


def test_summary_get_has_five_integer_fields():
    _, _, body = _get("/api/summary")
    assert len(body) == 5
    for key, value in body.items():
        assert isinstance(value, int) and not isinstance(value, bool), key
