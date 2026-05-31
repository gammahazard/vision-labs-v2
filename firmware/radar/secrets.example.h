// Copy this file to `secrets.h` (gitignored) and fill in your values.
//   cp secrets.example.h secrets.h

#define WIFI_SSID         "your-wifi-ssid"
#define WIFI_PASSWORD     "your-wifi-password"

// Replace <host> with the IP of your Vision Labs host (the machine running
// the dashboard container). Port is :8080 unless you've overridden it.
#define INGEST_URL        "http://192.168.1.10:8080/api/radars/ingest"

// 48 hex chars from POST /api/radars response. See README.md.
#define BEARER_TOKEN      "0123456789abcdef0123456789abcdef0123456789abcdef"

// Logged only — the bearer determines identity for the dashboard.
#define RADAR_ID          "radar1"
