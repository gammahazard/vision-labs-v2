"""Unit tests for routes/radars/_shared.py — token hash/verify, rate limiter,
registry lookup. No real Redis: tiny in-file FakeRedis."""

import json
import sys
from pathlib import Path

import pytest

_DASH = Path(__file__).parent.parent / "services" / "dashboard"
sys.path.insert(0, str(_DASH))

pytest.importorskip("redis")

from routes.radars._shared import (  # noqa: E402
    RateLimiter,
    hash_token,
    lookup_radar_by_token,
    verify_token,
)


# ----- hash_token --------------------------------------------------------

def test_hash_token_is_deterministic_and_hex():
    h = hash_token("abc")
    assert h == hash_token("abc")
    assert len(h) == 64
    int(h, 16)  # parses as hex


def test_hash_token_differs_for_different_inputs():
    assert hash_token("abc") != hash_token("abd")


# ----- verify_token ------------------------------------------------------

def test_verify_token_accepts_matching():
    h = hash_token("secret")
    assert verify_token("secret", h) is True


def test_verify_token_rejects_wrong_token():
    h = hash_token("secret")
    assert verify_token("not-it", h) is False


def test_verify_token_rejects_empty():
    h = hash_token("secret")
    assert verify_token("", h) is False


# ----- lookup_radar_by_token ---------------------------------------------

class _FakeRedis:
    def __init__(self, registry):
        self._registry = registry

    def hgetall(self, key):
        if key != "radars:registry":
            return {}
        return dict(self._registry)


def test_lookup_returns_matching_entry():
    h = hash_token("token-abc")
    entry = {"id": "radar1", "bearer_token_hash": h, "enabled": True}
    fake = _FakeRedis({"radar1": json.dumps(entry)})
    found = lookup_radar_by_token(fake, "token-abc")
    assert found is not None
    assert found["id"] == "radar1"


def test_lookup_returns_none_for_unknown_token():
    fake = _FakeRedis(
        {"radar1": json.dumps({"id": "radar1", "bearer_token_hash": hash_token("a")})}
    )
    assert lookup_radar_by_token(fake, "wrong-token") is None


def test_lookup_handles_corrupt_registry_entry():
    fake = _FakeRedis({"radar1": "not-json"})
    assert lookup_radar_by_token(fake, "any") is None


def test_lookup_returns_none_for_empty_token():
    fake = _FakeRedis({})
    assert lookup_radar_by_token(fake, "") is None
    assert lookup_radar_by_token(fake, None) is None


# ----- RateLimiter -------------------------------------------------------

def test_rate_limiter_allows_within_limit():
    rl = RateLimiter(max_per_sec=3)
    assert rl.allow("r1", now=100.0) is True
    assert rl.allow("r1", now=100.0) is True
    assert rl.allow("r1", now=100.0) is True


def test_rate_limiter_blocks_over_limit():
    rl = RateLimiter(max_per_sec=3)
    for _ in range(3):
        rl.allow("r1", now=100.0)
    assert rl.allow("r1", now=100.0) is False


def test_rate_limiter_resets_after_window():
    rl = RateLimiter(max_per_sec=3)
    for _ in range(3):
        rl.allow("r1", now=100.0)
    assert rl.allow("r1", now=100.0) is False
    assert rl.allow("r1", now=101.01) is True


def test_rate_limiter_independent_per_radar():
    rl = RateLimiter(max_per_sec=2)
    rl.allow("r1", now=100.0)
    rl.allow("r1", now=100.0)
    assert rl.allow("r1", now=100.0) is False
    assert rl.allow("r2", now=100.0) is True
