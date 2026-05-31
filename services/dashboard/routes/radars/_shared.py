"""Shared helpers for routes/radars/ — token hash/verify, rate limiter, registry lookup.

Populated incrementally over the next tasks. Kept thin so most logic stays
in the endpoint modules (ingest.py, crud.py).
"""

# Constants surface here for test imports; real values land in Task 3.
RADAR_INGEST_RATE_LIMIT = 50      # max POSTs per second per radar
RADAR_STATE_TTL_SEC = 30
RADAR_STREAM_MAXLEN = 10000
