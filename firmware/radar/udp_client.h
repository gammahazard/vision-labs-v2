// UDP fast-path client for radar ingest.
//
// Why UDP, not HTTP: the Arduino R4 WiFi's HTTP path goes through an AT-
// command bridge to the ESP32-S3 WiFi co-processor at 115200 baud, with
// per-AT-command vTaskDelay overhead. That caps HTTP throughput at ~2-3 Hz
// regardless of batching — confirmed empirically + via
// arduino/uno-r4-wifi-usb-bridge#55. UDP bypasses HTTP's request/response
// wait and pays only one AT command per packet, sustaining 55+ Hz on the
// same hardware (measured live during bring-up). For radar — ephemeral,
// loss-tolerant data — UDP is the natural fit.
//
// Wire format: each packet is a JSON object with the bearer token inline.
// See routes/radars/udp_ingest.py for the receiving side.

#pragma once
#include <Arduino.h>
#include <WiFiS3.h>
#include <WiFiUdp.h>
#include "secrets.h"
#include "ld2450.h"

class UdpClient {
public:
  void begin() {
    WiFi.begin(WIFI_SSID, WIFI_PASSWORD);
    _udp.begin(LOCAL_UDP_PORT);
  }

  bool wifi_up() { return WiFi.status() == WL_CONNECTED; }

  // Reconnect WiFi if down. Exponential backoff so we don't hammer the AP.
  void poll_wifi(unsigned long now_ms) {
    if (wifi_up()) { _backoff_ms = 1000; _next_try_ms = 0; return; }
    if (now_ms < _next_try_ms) return;
    WiFi.begin(WIFI_SSID, WIFI_PASSWORD);
    _next_try_ms = now_ms + _backoff_ms;
    if (_backoff_ms < 30000) _backoff_ms *= 2;
  }

  // Send one radar frame as a fire-and-forget UDP datagram. Returns true
  // if the local stack accepted the packet (no guarantee of delivery —
  // that's the point of UDP). Per-call cost is one AT command on the
  // ESP32 bridge, so 10 Hz radar fits easily in CPU budget.
  bool send_frame(const LD2450Frame &fr, uint32_t frame_seq) {
    if (!wifi_up()) return false;

    if (!_udp.beginPacket(DASHBOARD_HOST, DASHBOARD_PORT)) return false;

    String body;
    body.reserve(300);
    body += "{\"token\":\""; body += BEARER_TOKEN;
    body += "\",\"fw_version\":\"0.1.0\",\"frame_seq\":"; body += frame_seq;
    body += ",\"targets\":[";
    bool first = true;
    for (uint8_t slot = 0; slot < 3; slot++) {
      if (!fr.targets[slot].active) continue;
      if (!first) body += ",";
      first = false;
      body += "{\"slot\":"; body += slot;
      body += ",\"x\":"; body += fr.targets[slot].x_mm;
      body += ",\"y\":"; body += fr.targets[slot].y_mm;
      body += ",\"speed\":"; body += fr.targets[slot].speed_cms;
      body += ",\"res\":"; body += fr.targets[slot].res_mm;
      body += "}";
    }
    body += "]}";

    _udp.write((const uint8_t*)body.c_str(), body.length());
    return _udp.endPacket() != 0;
  }

private:
  WiFiUDP _udp;
  static constexpr uint16_t LOCAL_UDP_PORT = 8082;
  unsigned long _next_try_ms = 0;
  unsigned long _backoff_ms = 1000;
};
