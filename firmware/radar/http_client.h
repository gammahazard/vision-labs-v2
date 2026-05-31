// Minimal HTTP client for the radar ingest POST.
// Uses WiFiS3 (Arduino R4 WiFi). Reuses one WiFiClient across calls so we
// benefit from TCP keep-alive on a LAN. Falls back to per-request connect
// if keep-alive isn't honored.

#pragma once
#include <Arduino.h>
#include <WiFiS3.h>
#include "secrets.h"
#include "ld2450.h"

class IngestClient {
public:
  void begin() {
    WiFi.begin(WIFI_SSID, WIFI_PASSWORD);
    _parse_url();
  }

  bool wifi_up() { return WiFi.status() == WL_CONNECTED; }

  // Tries to reconnect WiFi if down. Caller should slow down POSTs on failure.
  void poll_wifi(unsigned long now_ms) {
    if (wifi_up()) { _backoff_ms = 1000; _next_try_ms = 0; return; }
    if (now_ms < _next_try_ms) return;
    WiFi.begin(WIFI_SSID, WIFI_PASSWORD);
    _next_try_ms = now_ms + _backoff_ms;
    if (_backoff_ms < 30000) _backoff_ms *= 2;
  }

  // Returns HTTP status code, or -1 on transport error.
  // halt_on_auth_error is set true if we got a 401/403/404 — caller should stop.
  int post_frame(const LD2450Frame &fr, uint32_t frame_seq, bool &halt_on_auth_error) {
    halt_on_auth_error = false;
    if (!wifi_up()) return -1;

    if (!_client.connected()) {
      if (!_client.connect(_host, _port)) return -1;
    }

    String body = _build_body(fr, frame_seq);

    _client.print("POST ");
    _client.print(_path);
    _client.println(" HTTP/1.1");
    _client.print("Host: "); _client.println(_host);
    _client.println("Authorization: Bearer " BEARER_TOKEN);
    _client.println("Content-Type: application/json");
    _client.println("Connection: keep-alive");
    _client.print("Content-Length: "); _client.println(body.length());
    _client.println();
    _client.print(body);

    int status = _read_status(500);   // 500 ms timeout
    if (status == 401 || status == 403 || status == 404) {
      halt_on_auth_error = true;
    }
    _drain_response(50);
    return status;
  }

private:
  WiFiClient _client;
  char _host[64] = {0};
  uint16_t _port = 8080;
  char _path[64] = {0};
  unsigned long _next_try_ms = 0;
  unsigned long _backoff_ms = 1000;

  void _parse_url() {
    // Very small parser; URL must be of form http://HOST:PORT/PATH
    const char *u = INGEST_URL;
    if (strncmp(u, "http://", 7) == 0) u += 7;
    const char *colon = strchr(u, ':');
    const char *slash = strchr(u, '/');
    if (!slash) slash = u + strlen(u);
    if (colon && colon < slash) {
      size_t hlen = colon - u;
      memcpy(_host, u, hlen); _host[hlen] = 0;
      _port = (uint16_t)atoi(colon + 1);
    } else {
      size_t hlen = slash - u;
      memcpy(_host, u, hlen); _host[hlen] = 0;
    }
    strncpy(_path, slash, sizeof(_path) - 1);
  }

  String _build_body(const LD2450Frame &fr, uint32_t frame_seq) {
    String s; s.reserve(256);
    s += "{\"fw_version\":\"0.1.0\",\"frame_seq\":"; s += frame_seq;
    s += ",\"targets\":[";
    bool first = true;
    for (uint8_t slot = 0; slot < 3; slot++) {
      if (!fr.targets[slot].active) continue;
      if (!first) s += ",";
      first = false;
      s += "{\"slot\":"; s += slot;
      s += ",\"x_mm\":"; s += fr.targets[slot].x_mm;
      s += ",\"y_mm\":"; s += fr.targets[slot].y_mm;
      s += ",\"speed_cms\":"; s += fr.targets[slot].speed_cms;
      s += ",\"res_mm\":"; s += fr.targets[slot].res_mm;
      s += "}";
    }
    s += "]}";
    return s;
  }

  int _read_status(unsigned long timeout_ms) {
    unsigned long start = millis();
    String line;
    while (millis() - start < timeout_ms) {
      while (_client.available()) {
        char c = _client.read();
        line += c;
        if (c == '\n') {
          int sp1 = line.indexOf(' ');
          int sp2 = line.indexOf(' ', sp1 + 1);
          if (sp1 > 0 && sp2 > sp1) {
            return line.substring(sp1 + 1, sp2).toInt();
          }
          return -1;
        }
      }
    }
    return -1;
  }

  void _drain_response(unsigned long timeout_ms) {
    unsigned long start = millis();
    while (millis() - start < timeout_ms && _client.available()) {
      _client.read();
    }
  }
};
