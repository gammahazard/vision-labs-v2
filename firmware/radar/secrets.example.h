// Copy this file to `secrets.h` (gitignored) and fill in your values.
//   cp secrets.example.h secrets.h

#define WIFI_SSID         "your-wifi-ssid"
#define WIFI_PASSWORD     "your-wifi-password"

// Dashboard host + UDP ingest port. The host must be reachable from the
// WiFi the Arduino joins; the port is bound by the dashboard's UDP listener
// (default 8081, see services/dashboard/routes/radars/udp_ingest.py).
// Docker-compose forwards 8081/udp on the host to the dashboard container.
#define DASHBOARD_HOST    "192.168.1.10"
#define DASHBOARD_PORT    8081

// 48 hex chars from `POST /api/radars/` response. See README.md.
// Inlined in every UDP packet (LAN-only trust model — same stance as
// HTTP bearer tokens, which are also plaintext over an HTTP connection).
#define BEARER_TOKEN      "0123456789abcdef0123456789abcdef0123456789abcdef"

// Logged only — the bearer token determines identity for the dashboard.
#define RADAR_ID          "radar1"
