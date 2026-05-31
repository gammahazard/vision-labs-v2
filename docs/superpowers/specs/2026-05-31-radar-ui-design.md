# Radar UI (Phase 2) — Design Spec

**Date:** 2026-05-31
**Status:** Approved (brainstorming phase)
**Builds on:** Phase 1 (`docs/superpowers/specs/2026-05-31-hlk-ld2450-radar-design.md`, shipped in PR #103 / commit `bdc87c2`)

---

## Summary

Add a browser-visible radar screen to the Vision Labs dashboard. Live WebSocket-driven Canvas rendering of HLK-LD2450 target dots over a polar grid, with per-target coordinate labels and trails. Standalone top-nav tab "🛰️ Radar". Multi-radar dropdown at the page header for when more than one radar is registered (works fine with just one too). Mount-position calibration and floor-plan overlay are explicitly deferred to Phase 3.

---

## Motivation

Phase 1 plumbed radar data into Redis. Verifying that the system worked required `redis-cli XLEN`/`XREVRANGE` — useful for debugging, not for daily use. Phase 2 makes the data visible at a glance: open the page, see dots that move when targets move. This is the natural "plug it in and see it work" experience the user expects after spending money on the hardware.

It also unblocks future phases (alerts, tracker fusion, multi-radar floor plans) by establishing the live-streaming UI pattern, the WebSocket route shape, and the Canvas renderer those features will build on.

---

## Goals

- **Live radar screen** — dots tracking radar targets within ~150 ms end-to-end
- **Coordinate labels under each dot** — live x/y/speed values, updating as the target moves
- **First-class navigation** — own top-nav tab alongside Cameras / AI / Telegram / Monitoring
- **Multi-radar safe from day one** — page works for any registered radar via `?radar_id=...`; small dropdown when ≥2 are registered, hidden cleanly when only 1
- **Same auth model as the rest of the dashboard** — `vl_session` cookie validated post-`ws.accept()`, matches `services/dashboard/websocket.py:111-117`
- **Same patterns as Phase 1** — additive only, no changes to existing routes/streams/contracts

## Non-goals (Phase 2)

- Mount-position calibration UI (where the radar is + which way it's pointing) — Phase 3
- Floor-plan upload + overlay — Phase 3
- Zone polygons / alert rules — Phase 4+
- Tracker fusion with camera person/vehicle tracks — Phase 4+
- Touch-screen interaction or mobile-optimized layout — Phase 2 is desktop browser only
- History / replay of past targets — only live data is rendered; the Redis stream's history exists but isn't surfaced

---

## Architecture

```
┌──────────────────────────────────────────────┐
│ Browser — /radar.html?radar_id=radar1        │
│                                              │
│ ┌─ <header> ────────────────────────────┐    │
│ │  🛰️ Radar     [▼ radar1 ▼]   ● online │   │
│ └───────────────────────────────────────┘    │
│ ┌─ <canvas> ─────────────────────────────┐   │
│ │      4m ⌒                              │   │
│ │   2m ⌒                                 │   │
│ │   1m ⌒        ●T0 (-534, 1387)         │   │
│ │              ●●○                       │   │
│ │  ◣═══════════●═════════════════◢       │   │
│ │             radar                      │   │
│ └───────────────────────────────────────┘    │
└──────┬───────────────────────────────────────┘
       │ WebSocket /ws/radar?radar_id=radar1
       ▼
┌──────────────────────────────────────────────┐
│ Dashboard                                    │
│ NEW: routes/radars/live.py — register(app)   │
│  • validates vl_session cookie post-accept   │
│  • reads radars:registry, refuses unknown id │
│  • XREAD radar:targets:<id> (block 100ms)    │
│  • forwards each entry as JSON over WS       │
└──────┬───────────────────────────────────────┘
       │ XREAD
       ▼
┌──────────────────────────────────────────────┐
│ Redis stream radar:targets:radar1            │
│ (already populated — Phase 1 backend)        │
└──────────────────────────────────────────────┘
```

**Render rate is independent of data rate.** Radar samples at 10 Hz; WebSocket forwards each sample within ~10 ms of arrival; `requestAnimationFrame` runs at 60 fps. The dot's *position* updates 10× per second; the *render* runs 60× per second, so animation is smooth and dot trails interpolate visually between data points (no chunky stepping).

**Auth:** session-cookie via the existing dashboard middleware. The WS handler accepts the upgrade first (mandatory to send a close frame with reason), then validates the `vl_session` cookie, then registry membership, then starts streaming. Same shape as `services/dashboard/websocket.py:111-117`.

**No new contracts.** Phase 1 added `RADAR_TARGETS_STREAM` / `RADAR_STATE_KEY` / `RADARS_REGISTRY_KEY`. Phase 2 reads them; nothing new to define.

---

## Components

### 1. `services/dashboard/routes/radars/live.py` — WebSocket handler

```
register(app: FastAPI) -> None
  Registers @app.websocket("/ws/radar") with the handler.
  Called once from server.py at startup (matches services/dashboard/websocket.py pattern).
```

**Handler shape (pseudocode):**
```python
async def radar_ws(ws: WebSocket):
    await ws.accept()
    token = ws.cookies.get("vl_session")
    if not token or not validate_session(token):
        await ws.close(code=4401, reason="Unauthorized")
        return
    radar_id = ws.query_params.get("radar_id", "").strip()
    if not radar_id:
        await ws.close(code=4400, reason="missing radar_id")
        return
    r = _get_redis()
    if not r.hget("radars:registry", radar_id):
        await ws.close(code=4404, reason="unknown radar_id")
        return
    try:
        await _stream_targets(ws, r, f"radar:targets:{radar_id}")
    except WebSocketDisconnect:
        return
    except Exception:
        try: await ws.close(code=1011, reason="server error")
        except Exception: pass

async def _stream_targets(ws, r, stream_key):
    last_id = "$"
    while True:
        resp = r.xread({stream_key: last_id}, block=100, count=10)
        for _stream, entries in (resp or []):
            for entry_id, fields in entries:
                last_id = entry_id
                await ws.send_json({
                    "frame_seq": int(fields["frame_seq"]),
                    "target_count": int(fields["target_count"]),
                    "targets": json.loads(fields["targets"]),
                })
```

**Internal helpers:**
- `_get_redis()` — indirection so tests can monkeypatch (mirrors the Phase 1 ingest/crud pattern)
- The cookie/registry checks are inlined; they're each one call and not worth extracting to `_shared.py`. Resist the urge to retroactively reshape Phase 1's shared module.

### 2. `services/dashboard/static/radar.html` — page shell

Plain HTML (~80 lines). Standard dashboard navbar with the new Radar tab marked active, a `<header>` band beneath it with the radar dropdown + status pill, then a `<canvas id="radarCanvas">` filling the rest of the viewport. Loads `js/core/nav.js` (existing camera-dropdown enhancer used by every other page) and `js/pages/radar.js` (new).

A small `<style>` block (~30 lines) inlines page-specific layout — canvas flex sizing, header band, dropdown styling, status pill — rather than spawning a `css/radar.css` file. The other dashboard pages each carry their own page-scoped CSS file (`css/cameras.css`, `css/monitoring.css`), and a separate file would be the consistent choice if the styling were more than ~30 lines. At 30 lines, inline is cleaner.

### 3. `services/dashboard/static/js/pages/radar.js` — Canvas renderer + WS client

~200 lines, plain JS (no framework — consistent with the existing dashboard JS surface).

**Three internal responsibilities, three helpers:**

| Helper | Job |
|---|---|
| `loadRadars()` | One-time `fetch('/api/radars/')` populates the dropdown. If exactly one radar is registered, the dropdown is `display:none` for a cleaner one-radar look. Reads `?radar_id=` from the URL on load; defaults to the first registered radar if absent. |
| `connectWS(radarId)` | Opens `ws://<host>/ws/radar?radar_id=<id>`. On `onmessage` parses JSON and pushes positions into per-slot trail buffers. On `onclose` reconnects with exponential backoff (1s → 2s → 4s → 30s cap). On `beforeunload` closes cleanly with code 1000. |
| `drawScene()` | `requestAnimationFrame` loop. Clears canvas, draws polar grid (range rings at 1m/2m/4m/6m + forward FOV cone at ~120°), draws each active slot's trail (older points fading), draws each current dot with white outline + coordinate label beside it. |

**Coordinate transform:** radar `(x_mm, y_mm)` → canvas `(px, py)` with origin at canvas center-bottom, +Y up, +X right. Scale = `min(canvas_w, canvas_h) / 13000` (visible 6.5m radius, small margin). Recomputed on `resize` events.

**Per-target state:**
```js
const trails = [[], [], []];   // index = slot 0/1/2; each entry: {x, y, speed}
const TRAIL_LENGTH = 30;        // ~3 seconds of history at 10 Hz
const SLOT_COLORS = [
  'rgba(239,68,68,0.95)',   // red — T0
  'rgba(59,130,246,0.95)',  // blue — T1
  'rgba(245,158,11,0.95)',  // orange — T2
];
```

Slot colors are accessibility-safe-enough at this saturation; no need for a color-picker UI.

**Empty state:** when all trails are empty, an inline `<div>` overlay in the canvas corner says "No targets in view". Hides as soon as any slot has data.

**Status pill behavior:** independent of the WS. Polls `GET /api/radars/<id>/state` once per second (a new lightweight endpoint we *could* add, OR we just check whether `radar_state:<id>` exists via `GET /api/radars/`). For v1 we infer status from "are we receiving frames" — if no `onmessage` fires for >5 seconds, status flips to "offline" cosmetically. No backend changes needed.

### 4. `services/dashboard/server.py` — one new line

After the existing `from routes.cameras import router as cameras_router` block (~line 167):

```python
from routes.radars import live as radars_live
```

After the existing `websocket.register(app)` call (~line 209):

```python
radars_live.register(app)
```

No prefix needed — `/ws/radar` is the absolute path.

### 5. Existing HTML pages — nav link insertion

Six files: `services/dashboard/static/{index,cameras,ai,telegram,monitoring,single}.html`. In each, locate the `<div class="navbar-links">` block and insert:

```html
<a href="/radar.html" class="nav-link">🛰️ Radar</a>
```

Placement: after the existing camera-related links (Home, Detail view, Cameras), grouped with the other sensor-and-data links (AI, Telegram, Monitoring). The exact ordering convention can be locked at implementation time.

On `radar.html` itself, the link gets the `nav-link--active` class for the highlighted-current-page styling.

---

## Data flow

### WS open

```
GET /ws/radar?radar_id=radar1 HTTP/1.1
Cookie: vl_session=<authed>
Upgrade: websocket
```

Order of checks: accept → cookie → query param → registry → start stream loop.

Close codes:

| Reason | Code |
|---|---|
| Missing/invalid `vl_session` | 4401 |
| Missing `radar_id` query | 4400 |
| `radar_id` not in registry | 4404 |
| Redis read error mid-stream | 1011 |
| Client closed cleanly | 1000 |

### WS messages (server → client)

One per accepted radar frame. JSON shape:

```json
{
  "frame_seq": 12345,
  "target_count": 2,
  "targets": [
    {"slot": 0, "x": -534, "y": 1387, "speed": 42, "res": 360},
    {"slot": 1, "x":  220, "y": 2890, "speed":  3, "res": 360}
  ]
}
```

Pass-through after parsing the JSON-encoded `targets` field on the stream entry. No transformation in the WS handler.

### Server-side XREAD loop

`last_id = "$"` on connect (tail-from-latest, no history replay). `block=100` ms gives idle disconnect-detection room while letting active streams flow without busy-waiting. `count=10` is a small burst-handling cushion.

### Browser-side render loop

WS connection drives data; an independent `requestAnimationFrame` loop drives rendering. They're decoupled so the canvas stays smooth at 60 fps even though radar data arrives at 10 Hz. Trails interpolate between data points visually.

### End-to-end latency (typical)

| Stage | Time |
|---|---|
| Radar samples a new frame | up to 100 ms (next 10 Hz tick) |
| Arduino parse + POST (keep-alive) | 30–80 ms |
| Dashboard validate + XADD | ~1 ms |
| WS handler XREAD pickup | sub-ms |
| WS send → browser onmessage | ~10 ms |
| requestAnimationFrame next tick | up to 16 ms |

**Total typical: 80–180 ms** from "person moves" to "dot updates." Floor is the radar's 10 Hz sample rate; can't go faster than the sensor.

---

## Error handling

| Failure | Client | Server |
|---|---|---|
| Browser network drop | `onclose` triggers reconnect (1s → 30s backoff cap); canvas keeps last frame; status pill "disconnected" | — |
| Server restart | Same as network drop | New handler runs fresh on reconnect with `last_id = "$"` |
| Missing/invalid cookie | WS upgrade returns 4401; JS reads close code, redirects `/login.html` | log + counter |
| Missing `radar_id` | 4400; JS shows "missing radar_id" inline | log |
| Unknown `radar_id` | 4404; JS shows "radar not found — deleted?" | log |
| Redis read error mid-stream | 1011; JS treats like a network drop, reconnects | log; per-request, doesn't affect other connections |
| No targets in FOV | Trails fade; overlay says "No targets in view" | server still emits frames with `target_count: 0` |
| Radar physically offline | No new frames; trails fade; status pill flips "offline" after >5s of no `onmessage` | XREAD just blocks until data appears |
| Multiple browser tabs | Each tab opens its own WS; independent state | one XREAD client per WS connection, fan-out is free |
| Browser navigates away | `beforeunload` calls `ws.close(1000)` | handler returns, releases Redis client |

**No retries on the server side.** Single failed `xread` closes WS with 1011 and the browser reconnects — simpler than per-failure backoff in the handler.

---

## Testing

| File | Coverage | Method |
|---|---|---|
| `tests/test_radar_live.py` (new) | 5 tests | `TestClient.websocket_connect()` against a `FastAPI()` app with `radars_live.register()` and a FakeRedis monkeypatched in |

**The five tests:**

1. **No `vl_session` cookie → 4401.** Open WS without cookie; expect `WebSocketDisconnect` with code 4401.
2. **Valid cookie, missing `radar_id` query → 4400.**
3. **Valid cookie, unknown `radar_id` → 4404.** Register no radar; open WS with `?radar_id=nope`.
4. **Valid cookie + registered radar + new XADD entry → message received on WS.** Register `radar1`, open WS, push one frame to the stream via FakeRedis's `xadd`-equivalent helper, assert the browser receives JSON with `frame_seq` + `target_count` + parsed `targets` list.
5. **Radar `enabled=false` does NOT block the WS.** Document this in the test docstring: `enabled` is enforced at *ingest* (the UDP listener — see `routes/radars/udp_ingest.py`), not at *read* (the WS just streams what's in the stream). If you want to hide a radar's data on the UI side, deregister it instead.

**No JS tests.** Consistent with how the rest of the dashboard treats client-side code (camera page, AI page, etc.). The Canvas renderer is pure transform math + drawing — failure modes are visually obvious in the manual smoke at the end of the implementation plan.

**Lint:** `ruff check .` must remain clean. `live.py` declares its imports explicitly. No `__all__` needed since it doesn't re-export anything beyond `register`.

**Manual verification (last step of the implementation plan):** open `http://localhost:8080/radar.html` in an authed browser; walk in front of the radar; the dot tracks within ~150 ms; coord label updates smoothly; trail fades behind motion; status pill stays "online"; canvas redraws at 60 fps (no visible chunkiness).

---

## Open questions / verify during implementation

1. **Status-pill data source.** Spec says "infer from `onmessage` cadence (no frames for >5s = offline)." Alternative is `GET /api/radars/<id>/state` polling, which is more accurate but adds a backend route. Lean toward the cadence-based approach in v1; revisit if false-positives bite.
2. **Trail length tuning.** 30 entries × 10 Hz = 3 seconds of history. Feels right for indoor pacing; might need to be shorter (1.5s) if multiple targets cross fast and the visual gets cluttered.
3. **Default radar when `?radar_id=` is absent.** Spec says "first registered." Could be "last-viewed-in-localStorage" instead. Defer to implementation phase based on what feels natural.
4. **Empty-state copy.** "No targets in view" vs "No motion detected" vs "Standby". Pick during implementation.
5. **Dropdown reload when a new radar is registered mid-session.** Not handled in v1 — user has to refresh the page. Acceptable since radar registration is a once-per-install operation.

---

## Phase 3 (future, not in this spec)

- **Mount-position calibration UI** — drag-to-place radar marker on a floor plan; rotate to set mount angle. Reads/writes `mount_x_mm`/`mount_y_mm`/`mount_angle_deg` on the registry entry (already stored from Phase 1).
- **Floor plan upload + transform** — PNG/SVG upload; radar coords transformed by `(rotate by angle) → (translate by mount xy)` so targets render on the floor plan in real-world coords.
- **Multi-radar single-canvas view** — all registered radars rendered together on the same floor plan, each contributing dots from its own FOV.
- **Zone polygons + alert rules** — draw polygons on the floor plan; "alert me when a target enters this polygon" — feeds into the existing Telegram alert pipeline.
- **Camera fusion** — combine radar dots with camera person tracks for low-light disambiguation. Needs the spec's mount-position transform to land first so both sources share a common coordinate space.
- **Tracker fusion** — `services/tracker/` subscribes to `radar:targets:*` and produces fused person tracks. Backend-only; UI passes through.
- **History scrubber** — slider lets you replay past frames from the Redis stream. UI nice-to-have once the stream's MAXLEN (10000 ≈ 17 min) earns its keep.
