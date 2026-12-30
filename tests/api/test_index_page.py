# Criterion (AC#12): GET / returns a web page (an HTML page that references
# local static assets only).
import os
import re
import urllib.request


def _get(path):
    base_url = os.environ["TFACTORY_TARGET_URL"]
    with urllib.request.urlopen(f"{base_url}{path}", timeout=10) as resp:
        return resp.status, resp.headers, resp.read().decode("utf-8", "replace")


def test_index_returns_200_html():
    status, headers, body = _get("/")
    assert status == 200
    assert "text/html" in headers.get("Content-Type", "")
    assert "<html" in body.lower()


def test_index_references_local_static_assets_only():
    _, _, body = _get("/")
    refs = re.findall(r'(?:src|href)\s*=\s*["\']([^"\']+)["\']', body, re.I)
    asset_refs = [r for r in refs if r.lower().endswith((".js", ".css"))]
    for ref in asset_refs:
        assert not re.match(r"^(https?:)?//", ref), ref
