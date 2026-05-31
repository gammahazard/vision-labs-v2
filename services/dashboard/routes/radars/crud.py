"""Radar lifecycle: GET /api/radars, POST /api/radars, DELETE /api/radars/<id>.

Session-authed (no _AUTH_EXEMPT entry). The cleartext bearer token is
returned exactly once by POST and never again.
"""

from fastapi import APIRouter

router = APIRouter()

# Routes populated in Task 4.
