"""Tests for routes/radars/ingest.py — POST /api/radars/ingest hot path."""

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

from routes.radars import ingest as ingest_mod  # noqa: E402
from routes.radars._shared import hash_token  # noqa: E402


class _FakeRedis:
    def __init__(self):
        self.hashes: dict[str, dict] = {}
        self.streams: dict[str, list] = {}
        self.ttls: dict[str, int] = {}
        self.write_should_fail = False

    def hgetall(self, key):
        return dict(self.hashes.get(key, {}))

    def hget(self, key, field):
        return self.hashes.get(key, {}).get(field)

    def hset(self, key, field=None, value=None, mapping=None):
        if self.write_should_fail:
            raise RuntimeError("redis simulated down")
        h = self.hashes.setdefault(key, {})
        if mapping:
            for k, v in mapping.items():
                h[k] = v if isinstance(v, str) else str(v)
        else:
            h[field] = value
        return 1

    def xadd(self, key, fields, maxlen=None, approximate=True):
        if self.write_should_fail:
            raise RuntimeError("redis simulated down")
        s = self.streams.setdefault(key, [])
        s.append((f"{len(s) + 1}-0", fields))
        return s[-1][0]

    def expire(self, key, seconds):
        self.ttls[key] = seconds
        return 1

    def ttl(self, key):
        return self.ttls.get(key, -2)


REGISTERED_TOKEN = "abc" * 16   # 48 chars
REGISTERED = {
    "id": "radar1",
    "name": "Test",
    "bearer_token_hash": hash_token(REGISTERED_TOKEN),
    "enabled": True,
    "mount_x_mm": 0,
    "mount_y_mm": 0,
    "mount_angle_deg": 0,
}


@pytest.fixture
def fake_redis(monkeypatch):
    fr = _FakeRedis()
    fr.hashes["radars:registry"] = {"radar1": json.dumps(REGISTERED)}
    monkeypatch.setattr(ingest_mod, "_get_redis", lambda: fr)
    monkeypatch.setattr(ingest_mod, "_rate_limiter", ingest_mod.RateLimiter())
    return fr


@pytest.fixture
def client():
    app = FastAPI()
    app.include_router(ingest_mod.router)
    return TestClient(app)


def _valid_body():
    return {
        "fw_version": "0.1.0",
        "frame_seq": 12345,
        "targets": [
            {"slot": 0, "x_mm": -534, "y_mm": 381, "speed_cms": 39, "res_mm": 360},
        ],
    }


def _hdrs(token=REGISTERED_TOKEN):
    return {"Authorization": f"Bearer {token}"}


# ----- happy path ---------------------------------------------------------

def test_valid_post_writes_stream_and_state_and_returns_200(client, fake_redis):
    resp = client.post("/ingest", json=_valid_body(), headers=_hdrs())
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body == {"ok": True, "frame_seq": 12345}

    stream = fake_redis.streams.get("radar:targets:radar1", [])
    assert len(stream) == 1
    entry = stream[0][1]
    assert entry["frame_seq"] == 12345
    assert entry["target_count"] == 1
    parsed = json.loads(entry["targets"])
    assert parsed == [{"slot": 0, "x": -534, "y": 381, "speed": 39, "res": 360}]

    state = fake_redis.hashes.get("radar_state:radar1", {})
    assert state["target_count"] == "1"
    assert state["fw_version"] == "0.1.0"
    assert fake_redis.ttl("radar_state:radar1") == 30


def test_empty_targets_is_valid(client, fake_redis):
    body = _valid_body()
    body["targets"] = []
    resp = client.post("/ingest", json=body, headers=_hdrs())
    assert resp.status_code == 200
    entry = fake_redis.streams["radar:targets:radar1"][0][1]
    assert entry["target_count"] == 0


# ----- auth ---------------------------------------------------------------

def test_missing_bearer_returns_401(client, fake_redis):
    resp = client.post("/ingest", json=_valid_body())
    assert resp.status_code == 401


def test_wrong_bearer_returns_401(client, fake_redis):
    resp = client.post("/ingest", json=_valid_body(), headers=_hdrs("bad-token"))
    assert resp.status_code == 401


def test_disabled_radar_returns_403(client, fake_redis):
    disabled = dict(REGISTERED, enabled=False)
    fake_redis.hashes["radars:registry"]["radar1"] = json.dumps(disabled)
    resp = client.post("/ingest", json=_valid_body(), headers=_hdrs())
    assert resp.status_code == 403


# ----- schema -------------------------------------------------------------

def test_missing_frame_seq_returns_422(client, fake_redis):
    body = _valid_body()
    del body["frame_seq"]
    resp = client.post("/ingest", json=body, headers=_hdrs())
    assert resp.status_code == 422


def test_four_targets_returns_422(client, fake_redis):
    body = _valid_body()
    body["targets"] = [
        {"slot": 0, "x_mm": 0, "y_mm": 0, "speed_cms": 0, "res_mm": 0},
        {"slot": 1, "x_mm": 0, "y_mm": 0, "speed_cms": 0, "res_mm": 0},
        {"slot": 2, "x_mm": 0, "y_mm": 0, "speed_cms": 0, "res_mm": 0},
        {"slot": 0, "x_mm": 0, "y_mm": 0, "speed_cms": 0, "res_mm": 0},
    ]
    resp = client.post("/ingest", json=body, headers=_hdrs())
    assert resp.status_code == 422


def test_x_out_of_range_returns_422(client, fake_redis):
    body = _valid_body()
    body["targets"][0]["x_mm"] = 100000
    resp = client.post("/ingest", json=body, headers=_hdrs())
    assert resp.status_code == 422


# ----- rate limit ---------------------------------------------------------

def test_rate_limit_triggers_at_51_in_one_second(client, fake_redis):
    for _ in range(50):
        r = client.post("/ingest", json=_valid_body(), headers=_hdrs())
        assert r.status_code == 200
    r = client.post("/ingest", json=_valid_body(), headers=_hdrs())
    assert r.status_code == 429
    assert r.headers.get("retry-after") == "1"


# ----- redis failure ------------------------------------------------------

def test_redis_write_failure_returns_503(client, fake_redis):
    fake_redis.write_should_fail = True
    resp = client.post("/ingest", json=_valid_body(), headers=_hdrs())
    assert resp.status_code == 503


# ----- TTL refresh --------------------------------------------------------

def test_state_ttl_refreshes_on_each_post(client, fake_redis):
    client.post("/ingest", json=_valid_body(), headers=_hdrs())
    fake_redis.ttls["radar_state:radar1"] = 5
    client.post("/ingest", json=_valid_body(), headers=_hdrs())
    assert fake_redis.ttl("radar_state:radar1") == 30
