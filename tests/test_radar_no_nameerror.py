"""Smoke test: every entrypoint in routes/radars/ imports cleanly and the
underlying handlers can be invoked with stub inputs without NameError /
AttributeError / ImportError (the R3-split bug class — see CLAUDE.md §0)."""

import json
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
from routes.radars import udp_ingest as udp_mod  # noqa: E402
from routes.radars._shared import hash_token  # noqa: E402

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
    # CRUD-only HTTP surface; ingest is UDP (registered separately in server.py)
    paths = {r.path for r in radars_router.routes}
    assert "/api/radars/" in paths
    assert "/api/radars/{radar_id}" in paths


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


def test_udp_process_packet_no_token(client):
    """UDP handler — bad-input path runs without NameError. Smoke only;
    behavior is exercised more thoroughly in test_radar_udp_ingest.py."""
    _, fr = client
    result = udp_mod.process_packet(fr, b"{}", ("192.168.5.13", 8082))
    assert result == "no_token"


def test_udp_process_packet_valid_path(client, monkeypatch):
    """UDP handler — happy path runs without NameError."""
    _, fr = client
    monkeypatch.setattr(udp_mod, "_rate_limiter", udp_mod.RateLimiter(max_per_sec=100))
    token = "deadbeef" * 6   # 48 chars
    fr.hashes["radars:registry"] = {
        "radar1": json.dumps({
            "id": "radar1", "name": "x",
            "bearer_token_hash": hash_token(token), "enabled": True,
        }),
    }
    packet = json.dumps({
        "token": token, "fw_version": "0.1.0", "frame_seq": 1, "targets": [],
    }).encode("utf-8")
    result = udp_mod.process_packet(fr, packet, ("192.168.5.13", 8082))
    assert result == "ok"
