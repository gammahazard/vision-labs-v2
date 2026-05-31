"""Regression: paths the setup wizard polls must stay in the setup-gate
exempt list, or fresh installs see misleading failures.

Background: the wizard's verify step (services/dashboard/static/js/pages/setup.js
~line 660) polls `/api/stats?camera=<id>` for 30s to confirm frames are landing.
During that step, `/data/setup-state/setup.json` hasn't been written yet
(that happens at step 8, /api/setup/complete), so the setup-gate middleware
(services/dashboard/server.py, _setup_exempt + the gate block) is still active.
If `/api/stats` isn't in the exempt list, every poll gets a 409 JSON response,
the verify step times out, and every camera is marked ✗ with the misleading
"wrong RTSP URL or credentials" diagnosis — sending users on a wild goose
chase debugging their RTSP setup when the actual cause is the gate.

Importing server.py from a test is awkward (it touches /data at module init),
so this test reads the source of the exempt constants directly.
"""

from pathlib import Path


_SERVER_PY = (
    Path(__file__).parent.parent
    / "services"
    / "dashboard"
    / "server.py"
)


def _exempt_exact_block() -> str:
    src = _SERVER_PY.read_text()
    marker = "_SETUP_GATE_EXEMPT_EXACT"
    idx = src.index(marker)
    open_brace = src.index("{", idx)
    close_brace = src.index("}", open_brace)
    return src[open_brace : close_brace + 1]


def test_api_stats_is_exempt():
    block = _exempt_exact_block()
    assert '"/api/stats"' in block, (
        "/api/stats must remain in _SETUP_GATE_EXEMPT_EXACT — the setup "
        "wizard's verify step polls it during step 5, before setup.json "
        "is written. Removing it makes fresh installs always fail verify."
    )


def test_camera_wizard_endpoints_still_exempt():
    block = _exempt_exact_block()
    for path in (
        "/api/cameras",
        "/api/cameras/next-slot",
        "/api/cameras/discover",
        "/api/cameras/test-rtsp",
        "/api/cameras/onvif-stream-uri",
    ):
        assert f'"{path}"' in block, f"{path} dropped from setup-gate exempt list"
