# HLK-LD2450 Radar Firmware

Arduino R4 WiFi firmware that reads HLK-LD2450 mmWave radar frames from
`Serial1` (256000 baud) and POSTs decoded targets to the Vision Labs
dashboard at `http://<dashboard>:8080/api/radars/ingest`.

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

Before the firmware can post, the radar has to be registered with the dashboard
to receive a cleartext token:

```bash
curl -X POST http://localhost:8080/api/radars/ \
  -H "Cookie: vl_session=<your authenticated session>" \
  -H "Content-Type: application/json" \
  -d '{"name":"Driveway"}'
```

The response contains a 48-hex-char `bearer_token` — that's the only time it's
returned in cleartext. Paste it into `secrets.h` as `BEARER_TOKEN`.

If you lose it: `DELETE /api/radars/radar1` and re-create — generates a new token.

## Status LED

- Solid: POST loop is healthy.
- Slow blink (1 Hz): WiFi not connected.
- Fast blink (5 Hz, halts posting): 401/404 — bad token or radar not registered. Physical reset required.
