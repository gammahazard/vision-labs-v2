"""Tests for routes/radars/udp_ingest.py — the UDP fast-path packet handler.

We test the sync `process_packet()` function directly with a FakeRedis,
which is the same pattern used for the HTTP ingest tests. Network-level
behavior (binding the socket, asyncio.DatagramProtocol) is left for the
end-to-end smoke."""

import json
import sys
from pathlib import Path

import pytest

_DASH = Path(__file__).parent.parent / "services" / "dashboard"
sys.path.insert(0, str(_DASH))

pytest.importorskip("redis")

from routes.radars import udp_ingest as udp_mod  # noqa: E402
from routes.radars._shared import hash_token  # noqa: E402


REGISTERED_TOKEN = "abc" * 16   # 48 chars
REGISTERED = {
    "id": "radar1",
    "name": "Test",
    "bearer_token_hash": hash_token(REGISTERED_TOKEN),
    "enabled": True,
}


class _FakeRedis:
    def __init__(self):
        self.hashes = {"radars:registry": {"radar1": json.dumps(REGISTERED)}}
        self.streams = {}
        self.ttls = {}
        self.write_should_fail = False

    def hgetall(self, key):
        return dict(self.hashes.get(key, {}))

    def hget(self, key, field):
        return self.hashes.get(key, {}).get(field)

    def hset(self, key, field=None, value=None, mapping=None):
        if self.write_should_fail:
            raise RuntimeError("simulated")
        h = self.hashes.setdefault(key, {})
        if mapping:
            for k, v in mapping.items():
                h[k] = v if isinstance(v, str) else str(v)
        else:
            h[field] = value
        return 1

    def xadd(self, key, fields, maxlen=None, approximate=True):
        if self.write_should_fail:
            raise RuntimeError("simulated")
        s = self.streams.setdefault(key, [])
        s.append((f"{len(s) + 1}-0", fields))
        return s[-1][0]

    def expire(self, key, seconds):
        self.ttls[key] = seconds
        return 1


@pytest.fixture
def fake_redis(monkeypatch):
    fr = _FakeRedis()
    # Fresh rate limiter per test so previous test calls don't bleed into bucket.
    monkeypatch.setattr(
        udp_mod, "_rate_limiter", udp_mod.RateLimiter(max_per_sec=100)
    )
    return fr


def _valid_payload(token=REGISTERED_TOKEN, **overrides):
    p = {
        "token": token,
        "fw_version": "0.1.0",
        "frame_seq": 42,
        "targets": [{"slot": 0, "x": -534, "y": 1387, "speed": 42, "res": 360}],
    }
    p.update(overrides)
    return json.dumps(p).encode("utf-8")


# ----- happy path -------------------------------------------------------

def test_valid_packet_writes_stream_and_state(fake_redis):
    result = udp_mod.process_packet(fake_redis, _valid_payload(), ("192.168.5.13", 8082))
    assert result == "ok"
    stream = fake_redis.streams["radar:targets:radar1"]
    assert len(stream) == 1
    entry = stream[0][1]
    assert entry["frame_seq"] == 42
    assert entry["target_count"] == 1
    assert json.loads(entry["targets"]) == [
        {"slot": 0, "x": -534, "y": 1387, "speed": 42, "res": 360}
    ]
    state = fake_redis.hashes["radar_state:radar1"]
    assert state["fw_version"] == "0.1.0"
    assert state["client_addr"] == "192.168.5.13"
    assert fake_redis.ttls["radar_state:radar1"] == 30


def test_empty_targets_is_valid(fake_redis):
    payload = json.dumps({
        "token": REGISTERED_TOKEN, "fw_version": "0.1.0", "frame_seq": 1, "targets": [],
    }).encode("utf-8")
    assert udp_mod.process_packet(fake_redis, payload, ("192.168.5.13", 8082)) == "ok"


# ----- auth -------------------------------------------------------------

def test_missing_token_returns_no_token(fake_redis):
    payload = json.dumps({"fw_version": "0.1.0", "frame_seq": 1, "targets": []}).encode()
    assert udp_mod.process_packet(fake_redis, payload, None) == "no_token"


def test_wrong_token_returns_auth_fail(fake_redis):
    assert udp_mod.process_packet(fake_redis, _valid_payload(token="bad-token"), None) == "auth_fail"


def test_disabled_radar_returns_disabled(fake_redis):
    fake_redis.hashes["radars:registry"]["radar1"] = json.dumps(
        {**REGISTERED, "enabled": False}
    )
    assert udp_mod.process_packet(fake_redis, _valid_payload(), None) == "disabled"


# ----- malformed payloads ----------------------------------------------

def test_invalid_json_returns_bad_json(fake_redis):
    assert udp_mod.process_packet(fake_redis, b"\xff\xfe not json", None) == "bad_json"


def test_oversized_payload_returns_bad_json(fake_redis):
    big = b"x" * (udp_mod.MAX_PACKET_SIZE + 1)
    assert udp_mod.process_packet(fake_redis, big, None) == "bad_json"


def test_missing_frame_seq_returns_bad_frame(fake_redis):
    payload = json.dumps({"token": REGISTERED_TOKEN, "fw_version": "0.1.0", "targets": []}).encode()
    assert udp_mod.process_packet(fake_redis, payload, None) == "bad_frame"


def test_four_targets_returns_bad_frame(fake_redis):
    payload = json.dumps({
        "token": REGISTERED_TOKEN, "fw_version": "0.1.0", "frame_seq": 1,
        "targets": [{"slot": s, "x": 0, "y": 0, "speed": 0, "res": 0} for s in range(4)],
    }).encode()
    assert udp_mod.process_packet(fake_redis, payload, None) == "bad_frame"


def test_target_with_non_int_field_returns_bad_frame(fake_redis):
    payload = json.dumps({
        "token": REGISTERED_TOKEN, "fw_version": "0.1.0", "frame_seq": 1,
        "targets": [{"slot": 0, "x": "oops", "y": 0, "speed": 0, "res": 0}],
    }).encode()
    assert udp_mod.process_packet(fake_redis, payload, None) == "bad_frame"


# ----- rate limit -------------------------------------------------------

def test_rate_limit_triggers(monkeypatch):
    fr = _FakeRedis()
    monkeypatch.setattr(udp_mod, "_rate_limiter", udp_mod.RateLimiter(max_per_sec=3))
    for _ in range(3):
        assert udp_mod.process_packet(fr, _valid_payload(), None) == "ok"
    assert udp_mod.process_packet(fr, _valid_payload(), None) == "rate_limited"


# ----- redis failure ----------------------------------------------------

def test_redis_failure_returns_redis_fail(fake_redis):
    fake_redis.write_should_fail = True
    assert udp_mod.process_packet(fake_redis, _valid_payload(), None) == "redis_fail"
