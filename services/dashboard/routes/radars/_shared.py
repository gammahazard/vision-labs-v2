"""Shared helpers for routes/radars/ — token hash/verify, rate limiter, registry lookup."""

import hashlib
import hmac
import json
import time
from collections import deque
from typing import Optional

# Constants — referenced by tests + endpoint modules. Tunable from one place.
RADAR_INGEST_RATE_LIMIT = 50      # max POSTs per second per radar
RADAR_STATE_TTL_SEC = 30
RADAR_STREAM_MAXLEN = 10000


def hash_token(token: str) -> str:
    """SHA-256 of token (no salt — 48-hex-char tokens have 192 bits of entropy,
    salt adds nothing for non-password high-entropy inputs)."""
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def verify_token(provided: str, expected_hash: str) -> bool:
    """Constant-time compare of sha256(provided) against expected_hash.
    Matches the pattern routes/metrics.py uses for METRICS_TOKEN."""
    if not provided:
        return False
    return hmac.compare_digest(hash_token(provided), expected_hash)


def lookup_radar_by_token(r, token: Optional[str]) -> Optional[dict]:
    """Scan radars:registry for a radar whose bearer_token_hash matches.
    Returns the radar config dict (parsed from JSON), or None.
    Robust to corrupt JSON entries (skips them)."""
    if not token:
        return None
    target_hash = hash_token(token)
    entries = r.hgetall("radars:registry")
    for _radar_id, raw_json in entries.items():
        try:
            entry = json.loads(raw_json)
        except (json.JSONDecodeError, TypeError, ValueError):
            continue
        if entry.get("bearer_token_hash") == target_hash:
            return entry
    return None


class RateLimiter:
    """Per-radar sliding 1-second window. In-memory only; resets on dashboard
    restart (acceptable per CLAUDE.md §3 — same stance as the brute-force gate)."""

    def __init__(self, max_per_sec: int = RADAR_INGEST_RATE_LIMIT) -> None:
        self.max = max_per_sec
        self._buckets: dict[str, deque[float]] = {}

    def allow(self, radar_id: str, now: Optional[float] = None) -> bool:
        now = now if now is not None else time.time()
        bucket = self._buckets.setdefault(radar_id, deque())
        while bucket and bucket[0] < now - 1.0:
            bucket.popleft()
        if len(bucket) >= self.max:
            return False
        bucket.append(now)
        return True
