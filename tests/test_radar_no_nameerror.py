"""Smoke test: every entrypoint in routes/radars/ imports cleanly and the
underlying handlers can be invoked with stub inputs without NameError /
AttributeError / ImportError (the R3-split bug class — see CLAUDE.md §0)."""

import sys
from pathlib import Path

import pytest

_DASH = Path(__file__).parent.parent / "services" / "dashboard"
sys.path.insert(0, str(_DASH))

pytest.importorskip("fastapi")
pytest.importorskip("redis")

from fastapi import FastAPI  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from routes.radars import router as radars_router  # noqa: E402
from routes.radars import crud as crud_mod  # noqa: E402
from routes.radars import ingest as ingest_mod  # noqa: E402

REGRESSION_MARKERS = (
    "is not defined",
    "has no attribute",
    "cannot import name",
)


class _FakeRedis:
    def __init__(self):
        self.hashes = {}
        self.streams = {}
        self.ttls = {}

    def hgetall(self, key):
        return dict(self.hashes.get(key, {}))

    def hget(self, key, field):
        return self.hashes.get(key, {}).get(field)

    def hset(self, key, field=None, value=None, mapping=None):
        h = self.hashes.setdefault(key, {})
        if mapping:
            for k, v in mapping.items():
                h[k] = v if isinstance(v, str) else str(v)
        else:
            h[field] = value
        return 1

    def hdel(self, key, field):
        if key in self.hashes and field in self.hashes[key]:
            del self.hashes[key][field]
            return 1
        return 0

    def delete(self, *keys):
        for k in keys:
            self.hashes.pop(k, None)
            self.streams.pop(k, None)
        return 0

    def exists(self, key):
        return 1 if (key in self.hashes or key in self.streams) else 0

    def xadd(self, key, fields, maxlen=None, approximate=True):
        self.streams.setdefault(key, []).append(("1-0", fields))
        return "1-0"

    def xlen(self, key):
        return len(self.streams.get(key, []))

    def expire(self, key, secs):
        self.ttls[key] = secs
        return 1

    def ttl(self, key):
        return self.ttls.get(key, -2)


@pytest.fixture
def client(monkeypatch):
    fr = _FakeRedis()
    monkeypatch.setattr(crud_mod, "_get_redis", lambda: fr)
    monkeypatch.setattr(ingest_mod, "_get_redis", lambda: fr)
    monkeypatch.setattr(ingest_mod, "_rate_limiter", ingest_mod.RateLimiter())
    app = FastAPI()
    app.include_router(radars_router)
    return TestClient(app), fr


def _no_regression_marker(response_text: str) -> None:
    for marker in REGRESSION_MARKERS:
        assert marker not in response_text, (
            f"Regression marker {marker!r} surfaced in response: {response_text[:300]}"
        )


def test_imports_clean_and_router_composed():
    assert radars_router is not None
    # The parent router exposes /api/radars/ + /api/radars/{id} + /api/radars/ingest
    paths = {r.path for r in radars_router.routes}
    assert "/api/radars/" in paths
    assert "/api/radars/{radar_id}" in paths
    assert "/api/radars/ingest" in paths


def test_crud_post_returns_clean_response(client):
    c, _ = client
    r = c.post("/api/radars/", json={"name": "smoke"})
    assert r.status_code == 200
    _no_regression_marker(r.text)


def test_crud_get_returns_clean_response(client):
    c, _ = client
    r = c.get("/api/radars/")
    assert r.status_code == 200
    _no_regression_marker(r.text)


def test_crud_delete_unknown_returns_clean_response(client):
    c, _ = client
    r = c.delete("/api/radars/no-such-radar")
    assert r.status_code == 404
    _no_regression_marker(r.text)


def test_ingest_without_bearer_returns_clean_401(client):
    c, _ = client
    r = c.post(
        "/api/radars/ingest",
        json={"fw_version": "0.1.0", "frame_seq": 1, "targets": []},
    )
    assert r.status_code == 401
    _no_regression_marker(r.text)


def test_ingest_with_valid_bearer_returns_clean_response(client):
    c, _ = client
    created = c.post("/api/radars/", json={"name": "smoke"}).json()
    token = created["bearer_token"]
    r = c.post(
        "/api/radars/ingest",
        json={"fw_version": "0.1.0", "frame_seq": 1, "targets": []},
        headers={"Authorization": f"Bearer {token}"},
    )
    assert r.status_code == 200
    _no_regression_marker(r.text)
