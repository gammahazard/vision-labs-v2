"""Tests for routes/radars/crud.py — radar lifecycle (POST/GET/DELETE)."""

import json
import re
import sys
from pathlib import Path

import pytest

_DASH = Path(__file__).parent.parent / "services" / "dashboard"
sys.path.insert(0, str(_DASH))

pytest.importorskip("fastapi")
pytest.importorskip("redis")

from fastapi import FastAPI  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from routes.radars import crud as crud_mod  # noqa: E402


class _FakeRedis:
    """Dict-backed FakeRedis: just enough for radar CRUD + stream existence checks."""

    def __init__(self):
        self.hashes: dict[str, dict] = {}
        self.streams: dict[str, list] = {}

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
        n = 0
        for k in keys:
            if k in self.hashes:
                del self.hashes[k]
                n += 1
            if k in self.streams:
                del self.streams[k]
                n += 1
        return n

    def exists(self, key):
        return 1 if (key in self.hashes or key in self.streams) else 0

    def xadd(self, key, fields, maxlen=None, approximate=True):
        s = self.streams.setdefault(key, [])
        s.append(("1-0", fields))
        return "1-0"

    def xlen(self, key):
        return len(self.streams.get(key, []))


@pytest.fixture
def fake_redis(monkeypatch):
    fr = _FakeRedis()
    monkeypatch.setattr(crud_mod, "_get_redis", lambda: fr)
    return fr


@pytest.fixture
def client():
    app = FastAPI()
    app.include_router(crud_mod.router)
    return TestClient(app)


# ----- POST /api/radars -----------------------------------------------------

def test_post_creates_radar_returns_cleartext_token(client, fake_redis):
    resp = client.post("/", json={"name": "Driveway"})
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["id"] == "radar1"
    assert re.fullmatch(r"[0-9a-f]{48}", body["bearer_token"])

    # Registry entry exists with the hash, not cleartext
    raw = fake_redis.hget("radars:registry", "radar1")
    entry = json.loads(raw)
    assert entry["name"] == "Driveway"
    assert "bearer_token_hash" in entry
    assert "bearer_token" not in entry
    assert entry["bearer_token_hash"] != body["bearer_token"]
    assert entry["enabled"] is True
    assert entry["mount_x_mm"] == 0
    assert entry["mount_y_mm"] == 0
    assert entry["mount_angle_deg"] == 0


def test_post_assigns_sequential_ids(client, fake_redis):
    a = client.post("/", json={"name": "A"}).json()
    b = client.post("/", json={"name": "B"}).json()
    c = client.post("/", json={"name": "C"}).json()
    assert (a["id"], b["id"], c["id"]) == ("radar1", "radar2", "radar3")


def test_post_rejects_name_too_long(client, fake_redis):
    resp = client.post("/", json={"name": "x" * 65})
    assert resp.status_code == 422


def test_post_rejects_missing_name(client, fake_redis):
    resp = client.post("/", json={})
    assert resp.status_code == 422


# ----- GET /api/radars ------------------------------------------------------

def test_get_lists_radars_without_hashes(client, fake_redis):
    client.post("/", json={"name": "Front"})
    client.post("/", json={"name": "Back"})
    resp = client.get("/")
    assert resp.status_code == 200
    rows = resp.json()
    assert len(rows) == 2
    for row in rows:
        assert "bearer_token_hash" not in row
        assert "bearer_token" not in row


def test_get_empty_when_no_radars(client, fake_redis):
    resp = client.get("/")
    assert resp.status_code == 200
    assert resp.json() == []


# ----- DELETE /api/radars/<id> ---------------------------------------------

def test_delete_removes_registry_and_state_preserves_stream(client, fake_redis):
    client.post("/", json={"name": "Test"})
    fake_redis.xadd("radar:targets:radar1", {"frame_seq": "1"})
    fake_redis.hset("radar_state:radar1", mapping={"last_seen_ts": "100"})

    resp = client.delete("/radar1")
    assert resp.status_code == 200
    assert fake_redis.hget("radars:registry", "radar1") is None
    assert fake_redis.exists("radar_state:radar1") == 0
    assert fake_redis.xlen("radar:targets:radar1") == 1


def test_delete_unknown_radar_returns_404(client, fake_redis):
    resp = client.delete("/nonexistent")
    assert resp.status_code == 404
