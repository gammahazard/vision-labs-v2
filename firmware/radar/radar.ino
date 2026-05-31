// HLK-LD2450 radar ingest firmware for Arduino R4 WiFi.
//
// Reads 30-byte frames from the radar on Serial1 (256000 baud), parses each
// frame, and fires it to the dashboard as a UDP datagram. UDP because the
// R4 WiFi's HTTP-over-AT-bridge architecture caps single-radar throughput
// at ~3 Hz, while UDP sustains 55+ Hz on the same hardware. See
// udp_client.h for the protocol details, and routes/radars/udp_ingest.py
// on the dashboard side for the receiver.

#include "ld2450.h"
#include "udp_client.h"
#include "secrets.h"

static UdpClient udp_client;
static uint8_t  frame_buf[LD2450_FRAME_LEN];
static uint8_t  frame_idx = 0;
static uint32_t frame_seq = 0;
static unsigned long last_led_toggle_ms = 0;
static bool     led_state = false;

void setup() {
  Serial.begin(115200);        // USB-CDC (debug log)
  Serial1.begin(256000);       // LD2450 UART
  pinMode(LED_BUILTIN, OUTPUT);
  udp_client.begin();
  Serial.println("[radar] booted");
}

// Slide bytes until we find LD2450_HEADER at the buffer start.
static void resync() {
  while (frame_idx > 0 && frame_buf[0] != LD2450_HEADER[0]) {
    for (uint8_t i = 1; i < frame_idx; i++) frame_buf[i - 1] = frame_buf[i];
    frame_idx--;
  }
}

void loop() {
  unsigned long now_ms = millis();
  udp_client.poll_wifi(now_ms);

  // LED status: solid when WiFi is up, slow blink when down.
  bool wifi = udp_client.wifi_up();
  unsigned long led_period = wifi ? 0 : 500;
  if (led_period > 0 && (now_ms - last_led_toggle_ms) >= led_period) {
    led_state = !led_state;
    digitalWrite(LED_BUILTIN, led_state ? HIGH : LOW);
    last_led_toggle_ms = now_ms;
  } else if (wifi) {
    digitalWrite(LED_BUILTIN, HIGH);
  }

  // Pull bytes from Serial1, one frame at a time.
  while (Serial1.available() && frame_idx < LD2450_FRAME_LEN) {
    frame_buf[frame_idx++] = (uint8_t)Serial1.read();
  }
  if (frame_idx < LD2450_FRAME_LEN) return;

  LD2450Frame fr;
  if (!ld2450_parse(frame_buf, fr)) {
    Serial.println("[radar] frame parse fail; resyncing");
    if (frame_idx > 0) {
      for (uint8_t i = 1; i < frame_idx; i++) frame_buf[i - 1] = frame_buf[i];
      frame_idx--;
      resync();
    }
    return;
  }
  frame_idx = 0;
  frame_seq++;

  // Fire-and-forget UDP. If a packet drops, the next one (100 ms later)
  // supersedes — exactly the right semantics for live radar position.
  if (!udp_client.send_frame(fr, frame_seq)) {
    Serial.println("[radar] udp send failed");
  }
}
