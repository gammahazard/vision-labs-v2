# HLK-LD2450 Radar Integration — Design Spec

**Date:** 2026-05-31
**Status:** ⚠️ **Superseded** — The HTTP ingest path described below was implemented (PR #103) then replaced by a UDP fast-path before any user-visible release. The R4 WiFi's HTTP-over-AT-bridge architecture caps single-radar throughput at ~3 Hz, which is below the radar's native 10 Hz rate; UDP bypasses this. Refer to `services/dashboard/routes/radars/udp_ingest.py` for the active implementation. The `/api/radars/ingest` HTTP endpoint described in this spec has been **fully removed**; CRUD endpoints on `/api/radars/` remain.
**Author:** brainstorming session with user

---

## Summary

Add a Hi-Link HLK-LD2450 24 GHz mmWave radar to the Vision Labs stack as a new sensor type. Frames flow Arduino R4 WiFi → HTTP POST → existing dashboard → Redis stream, mirroring the established producer-pumps-into-Redis pattern used by every detector service. v1 ships data-plumbing only; the radar-screen UI and tracker fusion are explicitly deferred.

---

## Motivation

The user has the radar physically wired to an Arduino R4 WiFi already, but nothing in the stack today consumes anything other than RTSP cameras. The radar adds two capabilities cameras can't:

- **Coordinate-precise target locations** (x/y in mm, up to 3 targets simultaneously) — natively rendered as the classic "radar screen with dots" the user wants
- **Privacy-respecting presence sensing** (no imagery, no face data) — usable in spaces a camera doesn't belong

This spec keeps the integration narrow: get frames into Redis. Use cases (radar screen UI, camera fusion, tracker integration) build on top of that foundation in later phases.

---

## Goals

- **Reliable data path** — radar UART bytes land in Redis within ~200 ms end-to-end, packet loss tolerated (10 Hz means a dropped frame is invisible)
- **Stack-pattern-conforming** — registry hash + per-sensor stream + state hash + dashboard CRUD, matching the camera shape
- **Multi-radar from day one** — schema supports N radars; install only needs to register one
- **Standalone sensor type** — independent of `cameras:registry`; no coupling that has to be designed in now
- **Auth model matches `/metrics`** — bearer token, route-level check, exempt from session-cookie middleware

## Non-goals (v1)

- Radar-screen UI (Phase 2)
- Tracker integration / event fusion with cameras (Phase 3+)
- Sending **commands** to the radar — requires a 3.3V/5V level shifter that the user does not have yet
- Configuration UI for mount position / region filters (Phase 2)
- Per-radar docker-compose profile gating (one ingest endpoint serves all radars)
- Authenticated dashboard UI for radar registration — v1 uses curl against `/api/radars`

---

## Hardware

**HLK-LD2450 module:**
- 24 GHz mmWave radar, tracks up to 3 humans simultaneously
- Output: 30-byte frames at ~10 Hz over UART at **256000 baud**
- Power: 5V; logic: **3.3V** (mismatch with R4's 5V GPIO)
- Bluetooth peripheral on by default — advertises `HLK-LD2450`. Worth disabling once we add command support; for v1 leave it alone (read-only).

**Arduino R4 WiFi:**
- Renesas RA4M1 + ESP32-S3 co-processor for WiFi
- `Serial1` on D0/D1 talks to the radar; `Serial` (USB-CDC) is for dev/debug
- 5V logic on GPIO

**Wiring (v1, read-only):**
```
Radar VCC  ─── 5V (R4)
Radar GND  ─── GND (R4)
Radar TX   ─── D0 / RX (R4)            ← 3.3V into a 5V input; the R4 reads 3.3V as HIGH
Radar RX   ─── (not connected in v1)    ← would need a level shifter
```

The "not connected" radar RX means we cannot send commands. Region filters, sensitivity tuning, Bluetooth disable, baud changes, factory reset — all defer to a future revision that adds a level shifter. Out of the box, the radar already tracks targets and streams them; commands are configuration on top.

---

## Architecture

```
┌─────────────────────┐
│  HLK-LD2450 radar   │
│  (3.3V UART, ~10Hz) │
└──────────┬──────────┘
           │ TX → RX (one wire + GND + 5V)
           ▼
┌──────────────────────────────────────┐
│ Arduino R4 WiFi firmware             │
│ • parse LD2450 frames (Serial1)      │
│ • JSON-encode active targets         │
│ • HTTP POST every 100 ms             │
│   Authorization: Bearer <per-radar>  │
│   Connection: keep-alive             │
└──────────┬───────────────────────────┘
           │ WiFi → LAN → host:8080
           ▼
┌──────────────────────────────────────┐    ┌──────────────────────────────┐
│ Dashboard (existing)                 │───▶│ Redis stream                 │
│ NEW route package: routes/radars/    │    │ radar:targets:<radar_id>     │
│ • POST /api/radars/ingest             │    │ (MAXLEN ~ 10000)             │
│   - bearer-token lookup vs registry  │    └──────────┬───────────────────┘
│   - schema validation (Pydantic)     │               │
│   - rate limit 50/s/radar            │               ▼
│   - XADD + HSET state + EXPIRE 30    │    ┌──────────────────────────────┐
│ • GET/POST/DELETE /api/radars        │    │ Future consumers (Phase 2+)  │
│   - CRUD on radars:registry          │    │ • radar-screen WebSocket     │
│   - token generated once at create   │    │ • tracker fusion             │
│   - hash stored, never the cleartext │    │ • Telegram alerts            │
└──────────────────────────────────────┘    └──────────────────────────────┘
```

**Why route-on-dashboard rather than separate service:**
- Radar generates ~2.5 KB/sec at 10 Hz — negligible compared to existing dashboard load
- Reuses existing HTTP server, auth-exempt allowlist pattern, FastAPI/Pydantic stack
- A separate service would duplicate `make_redis_client`, FastAPI scaffolding, the Dockerfile, the compose block, and the orchestrator gating for no gain
- If load ever justifies splitting, the route-level boundary makes a 1-PR refactor

**Why standalone (not camera-bound):**
- Radar is conceptually a different sensor type; camera coupling would force every consumer to know "is this a radar event or a camera event?"
- Cleaner schema: `cameras:registry` keeps its current contract; new `radars:registry` does its own thing
- Future fusion (Phase 3+) layers on top of two independent streams — easier than untangling pre-coupled data

---

## Components

### 1. Arduino R4 WiFi firmware (`firmware/radar/`)

**New top-level directory.** No firmware exists in the repo today; `firmware/` is a clean home that's clearly not a runtime service.

Files:
- `firmware/radar/radar.ino` — main sketch (`setup()` / `loop()`)
- `firmware/radar/ld2450.h` / `.cpp` — frame parser
- `firmware/radar/http_client.h` / `.cpp` — POST helper with keep-alive
- `firmware/radar/secrets.example.h` — template the user copies to `secrets.h` (gitignored)
- `firmware/radar/README.md` — wiring, build instructions, troubleshooting

`secrets.h` contents (filled in per-install):
```c
#define WIFI_SSID         "..."
#define WIFI_PASSWORD     "..."
#define INGEST_URL        "http://192.168.1.10:8080/api/radars/ingest"
#define BEARER_TOKEN      "<48-hex-chars>"  // from POST /api/radars response
#define RADAR_ID          "radar1"                    // for logging only; bearer determines identity
```

**Loop:**
1. `Serial1.available()` ≥ 30? Read up to one frame (handle partials by buffering across iterations)
2. Validate header (`AA FF 03 00`) and footer (`55 CC`) — if mismatch, drop bytes until next header
3. Decode 3 target slots (sign-magnitude → signed int16); skip all-zero slots
4. Encode JSON with non-empty targets (string built once, no `String` concatenation in the hot path)
5. POST to `INGEST_URL` with `Connection: keep-alive` and the bearer header; 500 ms timeout
6. Status LED: solid when posting OK; slow-blink WiFi down; fast-blink auth error (halt)

**Sign-magnitude decoding:** community docs disagree on whether MSB-set means positive or negative. **Verified during firmware bring-up using captured raw frames** (step 1 of implementation plan), before we lock the decoder. Either polarity is a one-line change in the parser.

**Failure modes (firmware side):**
- WiFi down → exponential backoff 1s → 2s → 4s → 8s → 16s → 30s cap
- 401 from server → fast-blink LED, halt POSTs until physical reset (don't hammer with bad auth)
- 404 from server → same as 401
- HTTP timeout (>500 ms) → drop frame, continue to next
- Watchdog timer set to 8 s — auto-reset on hang
- `parse_errors` counter included in periodic state POST (every 30 s, separate from frame POSTs)

### 2. Dashboard route package (`services/dashboard/routes/radars/`)

Package shape mirrors `routes/notifications/` (the established pattern from CLAUDE.md §6):

```
routes/radars/
├── __init__.py        # re-exports the FastAPI router + __all__
├── _shared.py         # constants, make_redis_client, token-hash + verify helpers
├── ingest.py          # POST /api/radars/ingest
└── crud.py            # GET/POST /api/radars + DELETE /api/radars/<id>
```

**`_shared.py`:**
- `RADAR_INGEST_RATE_LIMIT = 50` (POSTs/sec/radar; 5x safety margin over 10 Hz expected rate)
- `RADAR_STATE_TTL_SEC = 30`
- `RADAR_STREAM_MAXLEN = 10000` (≈ 17 min of history at 10 Hz)
- `_hash_token(token: str) -> str` → `sha256(token).hexdigest()`. **No salt** — tokens are 48 hex chars (192 bits of entropy), salt adds nothing for non-passwords
- `_verify_token(provided: str, expected_hash: str) -> bool` → `hmac.compare_digest(_hash_token(provided), expected_hash)` (constant-time, matches `routes/metrics.py:177`)
- `_lookup_radar_by_token(r, token) -> dict | None` — hashes the bearer, scans `radars:registry` for a matching `bearer_token_hash`, returns the radar config or `None`
- In-memory `_rate_limit_buckets: dict[str, deque[float]]` — same pattern as `auth.py`'s `_login_failures`. Per-radar-id, sliding 1-second window

**`ingest.py`:**
- Pydantic models for the request body — `TargetIn` (slot/x_mm/y_mm/speed_cms/res_mm with bounds) and `IngestRequest` (fw_version, frame_seq, targets ≤ 3)
- Single route `POST /api/radars/ingest`
- Order: extract bearer → `_lookup_radar_by_token` → 401 if no match → check rate limit → 429 if over → validate body → 422 if malformed → write stream + state → 200
- **Body intentionally does NOT include `radar_id`** — the bearer determines identity. Reduces attack surface (one radar can't spoof another's ID) and simplifies the firmware (no `secrets.h` value needs to match the registry exactly)

**`crud.py`:**
- `GET /api/radars` — session-authed; returns list. `bearer_token_hash` is never in the response
- `POST /api/radars` — session-authed; auto-assigns next free `radar_id` (radar1, radar2, …); generates a 48-hex-char token via `secrets.token_hex(24)` (192 bits of entropy); stores `{id, name, bearer_token_hash, mount_x_mm: 0, mount_y_mm: 0, mount_angle_deg: 0, enabled: true, created_at}`; **returns the cleartext token once** and only once
- `DELETE /api/radars/<id>` — session-authed; removes the registry entry + state hash; **leaves the stream intact** (history preserved for review)

**Server integration (`server.py`):**
- Add `/api/radars/ingest` to `_AUTH_EXEMPT` (cookie-less Arduino can't carry a session)
- Add to `_SETUP_GATE_EXEMPT_EXACT` so a fresh install with an unfinished wizard doesn't 409 a flashed radar
- Mount the router alongside the existing ones: `from routes.radars import router as radars_router; app.include_router(radars_router, prefix="/api/radars")` — matches the `cameras_router` pattern at `server.py:166`

### 3. Contracts addition (`contracts/streams.py`)

```python
# Radar (HLK-LD2450 family)
RADAR_TARGETS_STREAM = "radar:targets:{radar_id}"
RADAR_STATE_KEY = "radar_state:{radar_id}"
RADARS_REGISTRY_KEY = "radars:registry"
```

Plus a small docstring noting the radar coordinate convention (`x` positive right, `y` positive forward away from the radar; signed mm with ~6 m max).

### Components explicitly NOT in v1

- **No new docker-compose service** — route on dashboard
- **No orchestrator profile gate** — one ingest endpoint serves N radars
- **No tracker hookup** — `tracker` doesn't subscribe to `radar:targets:*` in v1
- **No UI** — registration is curl; status check is `redis-cli HGETALL radar_state:radar1`
- **No level shifter, no command path** — Arduino can read but not write
- **No dashboard MQTT publisher / HomeKit bridge** — radar is just another producer; downstream integrations come later

---

## Data flow

### Step 1 — Radar UART → Arduino

LD2450 emits a 30-byte frame at ~10 Hz:

```
AA FF 03 00 | <target0: 8B> | <target1: 8B> | <target2: 8B> | 55 CC
```

Each 8-byte target block:

```
x_lo  x_hi   →  signed int16, sign-magnitude (high byte's MSB = sign; mm)
y_lo  y_hi   →  signed int16, sign-magnitude (mm)
spd_lo spd_hi → signed int16, sign-magnitude (cm/s)
res_lo res_hi → unsigned uint16 (mm — radar's per-target resolution)
```

All-zero block = empty slot. Sign-bit polarity verified on real captured frames during step 1 of implementation; one-line fix either direction.

### Step 2 — Arduino → POST

```http
POST /api/radars/ingest HTTP/1.1
Host: <dashboard>:8080
Authorization: Bearer <per-radar-token>
Connection: keep-alive
Content-Type: application/json

{
  "fw_version": "0.1.0",
  "frame_seq": 12345,
  "targets": [
    {"slot": 0, "x_mm": -1234, "y_mm": 5678, "speed_cms": 12, "res_mm": 80},
    {"slot": 1, "x_mm":   234, "y_mm": 1234, "speed_cms": -5, "res_mm": 80}
  ]
}
```

- 1 POST per frame (~10/sec). ~250 B per request. Keep-alive avoids per-frame TCP handshake.
- `radar_id` **not** in body (bearer determines identity).
- Empty `targets: []` is valid (radar sees nothing).

### Step 3 — Dashboard route validates and stores

Order of checks:

| Check | Failure response |
|---|---|
| Bearer header present | 401 |
| Bearer hash found in `radars:registry` | 401 |
| Radar `enabled` flag true | 403 |
| Rate limit ≤ 50/s for this radar | 429 (+ `Retry-After: 1`) |
| Pydantic schema valid | 422 |
| `len(targets) ≤ 3` | 422 |
| Redis write succeeds | 503 |

Success: `200 {"ok": true, "frame_seq": 12345}`.

### Step 4 — Redis stream entry

```
XADD radar:targets:radar1 MAXLEN ~ 10000 *
  frame_seq      12345
  target_count   2
  targets        '[{"slot":0,"x":-1234,"y":5678,"speed":12,"res":80},
                   {"slot":1,"x":234,"y":1234,"speed":-5,"res":80}]'
```

JSON-encoded `targets` field matches the existing `detections:pose:{cam}` shape (per the audit fan-out's contracts inventory). Flat-field XADD would awkwardly spread a variable-length list across `t0_x`, `t1_x`, … fields.

### Step 5 — Redis state hash

```python
r.hset(state_key, mapping={
    "last_seen_ts": frame_ts,
    "target_count": len(targets),
    "fw_version": fw_version,
    "client_addr": request.client.host,
})
r.expire(state_key, 30)   # plain EXPIRE, not HEXPIRE — TTL applies to the whole key
```

If no frame arrives within 30 s, the key disappears and downstream consumers know the radar is offline. (No HEXPIRE — that's a Redis 7.4+ per-field feature we don't need; whole-key EXPIRE matches the existing `face-recognizer` pattern at `recognizer.py:942`.)

### Step 6 — Registry entry

Stored as `radars:registry[<radar_id>]` (JSON-encoded value):

```json
{
  "id": "radar1",
  "name": "Driveway",
  "mount_x_mm": 0,
  "mount_y_mm": 0,
  "mount_angle_deg": 0,
  "enabled": true,
  "bearer_token_hash": "sha256-hex-64-chars",
  "created_at": "2026-05-31T15:30:00Z"
}
```

`mount_*` fields are zero-initialized placeholders for Phase 2's UI (floor-plan overlay). Future readers see them from day one; no schema migration when the UI lands.

### Step 7 — Registration flow (v1 = curl, v2 = UI)

```bash
# Once per radar:
curl -X POST http://localhost:8080/api/radars \
  -H "Cookie: vl_session=<authed>" \
  -H "Content-Type: application/json" \
  -d '{"name":"Driveway"}'

# Response (cleartext token visible exactly once):
{"id":"radar1","bearer_token":"<48-hex-chars>"}

# User pastes the 48-hex-char token into firmware/radar/secrets.h, flashes the Arduino.
```

If the user loses the token, they delete the radar (`DELETE /api/radars/radar1`) and re-create it — generating a new token. The stream history under `radar:targets:radar1` is preserved across delete+recreate (the stream key is unaffected by registry CRUD).

---

## Error handling

| Failure | Arduino side | Dashboard side |
|---|---|---|
| Radar offline (no Serial1 bytes for ≥ 2 s) | LED status; no POSTs sent; firmware keeps polling | `radar_state` TTL expires → offline badge |
| Malformed UART frame (bad header/footer) | Skip frame, increment `parse_errors`, continue | — |
| All-zero targets | POST with `targets: []` | 200; stream entry with `target_count: 0` |
| WiFi down | Exponential backoff 1→30 s; drop in-flight frames (no buffer) | — |
| HTTP timeout / 5xx | Drop frame, move to next; backoff on persistent failure | — |
| 401 Unauthorized | LED error; **halt POSTs until physical reset** | Log; metrics counter |
| 404 unknown radar | Same as 401 | Log; metrics counter |
| 403 radar disabled | Same as 401 (operator deliberately turned it off) | Log |
| 422 schema violation | Log to USB-Serial; continue (next frame may be valid) | Log first 200 B of payload (auth header scrubbed) |
| 429 rate-limited | Honor `Retry-After: 1`; continue | Track per-radar counter |
| Redis write fails | Receive 503; drop frame; retry next | 503 to client; metrics counter |
| Arduino crash / hang | Watchdog (8 s) → auto-reset | — |
| Arduino floods POSTs (firmware bug) | — | Soft rate limit at the route; excess → 429 |
| Token leakage | — | v1: delete + recreate radar to rotate; Phase 2 adds explicit rotate-token UI |

**No buffering / no replay on the Arduino.** Fresh frames matter more than old ones — if WiFi was down for 5 seconds, we don't want a burst of 50 stale frames; we want the current one. This is intentional and simplifies the firmware substantially.

---

## Testing

All Python-side. Firmware parsing logic is intentionally not unit-tested in this repo — the contract is JSON-over-HTTP; we trust the firmware (and validate at the route boundary).

### `tests/test_radar_ingest.py`

FastAPI TestClient + FakeRedis (same pattern as `tests/test_routes.py`):

- Valid POST → 200, exactly one stream entry, state hash updated, TTL = 30
- Bearer header missing → 401
- Bearer header present but no matching hash in registry → 401
- Radar `enabled: false` → 403
- Body missing `frame_seq` → 422
- `targets` with 4 entries → 422 (max 3)
- `x_mm` out of plausible range (e.g., 100000 mm = 100 m) → 422
- Empty `targets: []` → 200 (valid: radar saw nothing)
- 51st POST within 1 second for the same radar → 429 with `Retry-After: 1`
- Stale state hash present, valid POST → TTL refreshes (HGETALL still returns data, `r.ttl()` ≈ 30)
- Concurrent posts to two different radars don't share the rate-limit bucket
- Redis write failure → 503

### `tests/test_radar_crud.py`

- `POST /api/radars {"name":"Test"}` → 200 + `{"id":"radar1","bearer_token":"<48 hex chars>"}` — assert the token matches `^[0-9a-f]{48}$`
- Calling `POST /api/radars` twice in succession yields `radar1` then `radar2`
- The cleartext token is **never** retrievable after creation (no `GET /api/radars/<id>` returns it; `GET /api/radars` doesn't include `bearer_token_hash` either)
- `DELETE /api/radars/radar1` → registry entry removed, state hash removed, stream untouched (XLEN of the stream unchanged)
- Creating a radar with a duplicate `name` is allowed (names are non-unique; only `id` is the key)
- `POST` body with `name` longer than 64 chars → 422

### `tests/test_radar_no_nameerror.py`

Per the CLAUDE.md §0 / §7 convention — guards against the R3-style import-loss bug:
- Import every entrypoint in `routes/radars/` and call it with stub args
- Assert no `NameError`, `AttributeError`, or `ImportError` strings appear in any response

### Lint

- `ruff check .` must remain clean
- `routes/radars/__init__.py` declares `__all__` for the F401 re-export pattern (per CLAUDE.md §7)

### Manual verification (firmware bring-up, not in pytest)

Step 1 of the implementation plan: a "raw bridge" diagnostic sketch that pipes Serial1 → Serial (USB-CDC) with no parsing. Plug the Arduino into the WSL host via `usbipd attach --busid <id>`, run a Python script that reads `/dev/ttyACM0` at 256000 baud, captures 10 seconds of bytes to a file, and confirms:
- Frame headers `AA FF 03 00` appear at regular ~100 ms intervals
- Footers `55 CC` close each frame
- Total frame size is exactly 30 bytes
- Sign-bit polarity matches a known-good visualization (walk in front of the radar, watch x/y sign flips relative to LED position)

This captured-frames file becomes the corpus for any future parser regression test if we ever decide to add Python-side LD2450 parsing.

---

## Open questions / verify during implementation

1. **Sign-magnitude polarity** — community sources disagree. Resolve during step 1 (diagnostic capture). Single-line fix in `ld2450.cpp`.
2. **HTTP keep-alive on the R4** — the `WiFiS3` library's `WiFiClient` may close after each request despite the header. If so, falling back to per-request connections still works at 10 Hz; latency goes from ~30 ms to ~80 ms per POST. Acceptable.
3. **Rate-limit accuracy across server restarts** — the in-memory bucket resets on dashboard restart. Acceptable per CLAUDE.md §3 (same stance as the brute-force gate; restart = fresh slate is fine for a LAN single-operator install).
4. **`mount_*` orientation convention** — Phase 2 UI work, but worth deciding now: is `mount_angle_deg = 0` "radar points along +Y" or "radar points along +X"? Spec'd as +Y (matches radar-native coords); confirm before any UI work.
5. **Should `radar_state:<id>` survive `DELETE /api/radars/<id>`?** Spec says no (state goes with the registry entry; stream history stays). User can override if they want post-mortem "what was the radar seeing right before I deleted it" — but that's the stream's job.

---

## Phase 2 (future, not in this spec)

- **Radar-screen UI** — Canvas-based polar/cartesian overlay; reads via WebSocket subscription to `radar:targets:<id>`; choice of "single radar tab", "Monitoring tab panel", or "pinned to a camera" is parked
- **Mount-position config UI** — sliders for `mount_x_mm` / `mount_y_mm` / `mount_angle_deg` so the radar's frame of reference maps onto a floor plan
- **Token rotation UI** — "Rotate token" button on each radar (v1: delete + recreate to rotate)
- **Region-filter commands TO the radar** — requires level shifter; turns the radar into a smart sensor that ignores known-clutter zones in firmware
- **Bluetooth-off command** — disable the radar's BT advertisement (security hygiene)
- **Tracker fusion** — combine radar targets with camera-based person tracks for low-light disambiguation / false-positive suppression
- **Telegram alerts on radar events** — `radar_target_appeared`, `radar_target_lost`, `radar_target_speed_exceeded` etc., gated by zones and time-of-day rules
- **Multi-radar mounting visualization** — show all radars on one floor plan with their FOV cones
