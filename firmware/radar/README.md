# HLK-LD2450 Radar Firmware

Arduino R4 WiFi firmware that reads HLK-LD2450 mmWave radar frames from
`Serial1` (256000 baud) and fires them as **UDP datagrams** to the Vision
Labs dashboard's UDP ingest endpoint on port 8081.

## Why UDP, not HTTP

The R4 WiFi's HTTP path is bottlenecked by its internal AT-command bridge
to the ESP32-S3 WiFi co-processor (115200 baud + per-AT-command
`vTaskDelay` overhead). HTTP single-radar throughput caps at ~3 Hz on
this hardware regardless of batching, which is way below the radar's
native 10 Hz output rate. UDP bypasses HTTP's request/response wait and
pays only one AT command per packet, comfortably sustaining 50+ Hz on
the same hardware.

For ephemeral, loss-tolerant data like live radar positions, UDP is the
right primitive: if a packet drops, the next 100 ms supersedes it.

## Wiring (read-only, v1)

| Radar pin | Arduino pin |
|-----------|-------------|
| VCC       | 5V          |
| GND       | GND         |
| TX        | D0 (Serial1 RX) |
| RX        | *not connected* (commands need a 3.3V/5V level shifter) |

## Build + flash from WSL

1. Ensure the Arduino is forwarded to WSL via `usbipd attach --wsl --busid <id>`.
2. Confirm `arduino-cli board list` shows `/dev/ttyACM0` as `arduino:renesas_uno:unor4wifi`.
3. Copy `secrets.example.h` → `secrets.h` and fill in your values (gitignored).
4. Build:
   ```bash
   arduino-cli compile --fqbn arduino:renesas_uno:unor4wifi firmware/radar
   ```
5. Upload:
   ```bash
   arduino-cli upload -p /dev/ttyACM0 --fqbn arduino:renesas_uno:unor4wifi firmware/radar
   ```

## Generating a bearer token

Before the firmware can post, register the radar with the dashboard:

```bash
curl -X POST http://localhost:8080/api/radars/ \
  -H "Cookie: vl_session=<your authenticated session>" \
  -H "Content-Type: application/json" \
  -d '{"name":"Driveway"}'
```

The response contains a 48-hex-char `bearer_token` — paste it into
`secrets.h` as `BEARER_TOKEN`. The token is sent inline in every UDP
packet's JSON body (LAN-only trust model; same stance as HTTP bearer
tokens which are also plaintext over a connection).

If you lose it: `DELETE /api/radars/radar1` then re-register.

## Network requirements

- UDP port **8081** must be reachable from the WiFi network the Arduino
  joins to the host running the dashboard container.
- `docker-compose.yml` maps `8081:8081/udp` on the dashboard service.
  On Windows + Docker Desktop this typically auto-creates the
  corresponding Windows Firewall rule. If you find packets aren't
  arriving despite the Arduino sending, manually add an inbound UDP rule
  for port 8081 in admin PowerShell:
  ```powershell
  New-NetFirewallRule -DisplayName "VL Radar UDP" -Direction Inbound -Protocol UDP -LocalPort 8081 -Action Allow
  ```

## Status LED

- **Solid:** WiFi connected (packets are being fired regardless of whether
  they reach the dashboard — UDP is fire-and-forget).
- **Slow blink (1 Hz):** WiFi not connected; reconnecting with backoff.

## Wire format

Each UDP datagram is a single JSON object:

```json
{
  "token":      "<48 hex chars>",
  "fw_version": "0.1.0",
  "frame_seq":  12345,
  "targets":    [{"slot":0,"x":-534,"y":1387,"speed":42,"res":360}]
}
```

Token validation happens on the dashboard side via the same
`sha256(token)` lookup against `radars:registry` that HTTP CRUD uses.
