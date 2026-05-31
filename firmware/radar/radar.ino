// HLK-LD2450 radar ingest firmware for Arduino R4 WiFi.
// See README.md for wiring + build instructions.

#include "ld2450.h"
#include "http_client.h"
#include "secrets.h"

static IngestClient ingest;
static uint8_t  frame_buf[LD2450_FRAME_LEN];
static uint8_t  frame_idx = 0;
static uint32_t frame_seq = 0;
static bool     halted = false;
static unsigned long last_led_toggle_ms = 0;
static bool     led_state = false;

void setup() {
  Serial.begin(115200);        // USB-CDC (debug log)
  Serial1.begin(256000);       // LD2450 UART
  pinMode(LED_BUILTIN, OUTPUT);
  ingest.begin();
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
  ingest.poll_wifi(now_ms);

  bool wifi = ingest.wifi_up();
  unsigned long led_period = halted ? 100 : (wifi ? 0 : 500);
  if (led_period > 0 && (now_ms - last_led_toggle_ms) >= led_period) {
    led_state = !led_state;
    digitalWrite(LED_BUILTIN, led_state ? HIGH : LOW);
    last_led_toggle_ms = now_ms;
  } else if (wifi && !halted) {
    digitalWrite(LED_BUILTIN, HIGH);
  }

  if (halted) {
    while (Serial1.available()) Serial1.read();
    return;
  }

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

  bool halt = false;
  int status = ingest.post_frame(fr, frame_seq, halt);
  if (halt) {
    halted = true;
    Serial.print("[radar] HALT: auth status ");
    Serial.println(status);
    return;
  }
  if (status < 0) {
    Serial.println("[radar] post: transport error");
  } else if (status != 200) {
    Serial.print("[radar] post status ");
    Serial.println(status);
  }
}
