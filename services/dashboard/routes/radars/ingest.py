"""POST /api/radars/ingest — high-frequency hot path for radar frames.

Bypasses dashboard session-auth via _AUTH_EXEMPT in server.py; gated by
bearer token at the route level (same pattern as /metrics).
"""

from fastapi import APIRouter

router = APIRouter()

# Routes populated in Task 5.
