// HLK-LD2450 frame parser — header-only.
//
// Frame format (30 bytes, ~10 Hz @ 256000 baud):
//   AA FF 03 00  | <target0: 8B> | <target1: 8B> | <target2: 8B> | 55 CC
//
// Each 8-byte target block: x_lo x_hi y_lo y_hi spd_lo spd_hi res_lo res_hi
// Values use sign-magnitude (NOT two's complement):
//   high-byte MSB set => positive; MSB clear => negative
//   magnitude = ((high & 0x7F) << 8) | low
// All-zero target slot means "empty".
//
// Sign-bit polarity verified against captured live frames during bring-up
// on 2026-05-31; do not flip without re-verifying.

#pragma once
#include <Arduino.h>

constexpr uint8_t LD2450_FRAME_LEN = 30;
constexpr uint8_t LD2450_HEADER[4] = {0xAA, 0xFF, 0x03, 0x00};
constexpr uint8_t LD2450_FOOTER[2] = {0x55, 0xCC};

struct LD2450Target {
  int16_t x_mm;
  int16_t y_mm;
  int16_t speed_cms;
  uint16_t res_mm;
  bool active;   // false = empty slot (all zeros)
};

struct LD2450Frame {
  LD2450Target targets[3];
  uint8_t target_count;   // count of `active=true` entries
};

inline int16_t ld2450_decode_signed(uint8_t lo, uint8_t hi) {
  int16_t mag = ((hi & 0x7F) << 8) | lo;
  return (hi & 0x80) ? mag : -mag;
}

inline bool ld2450_target_is_empty(const uint8_t *block) {
  for (uint8_t i = 0; i < 8; i++) if (block[i] != 0) return false;
  return true;
}

// Parses a 30-byte frame buffer into a LD2450Frame.
// Returns true if header + footer match, false otherwise (caller should drop).
inline bool ld2450_parse(const uint8_t *buf, LD2450Frame &out) {
  for (uint8_t i = 0; i < 4; i++) if (buf[i] != LD2450_HEADER[i]) return false;
  if (buf[28] != LD2450_FOOTER[0] || buf[29] != LD2450_FOOTER[1]) return false;

  out.target_count = 0;
  for (uint8_t slot = 0; slot < 3; slot++) {
    const uint8_t *blk = buf + 4 + slot * 8;
    if (ld2450_target_is_empty(blk)) {
      out.targets[slot].active = false;
      continue;
    }
    out.targets[slot].x_mm     = ld2450_decode_signed(blk[0], blk[1]);
    out.targets[slot].y_mm     = ld2450_decode_signed(blk[2], blk[3]);
    out.targets[slot].speed_cms = ld2450_decode_signed(blk[4], blk[5]);
    out.targets[slot].res_mm   = ((uint16_t)blk[7] << 8) | blk[6];
    out.targets[slot].active = true;
    out.target_count++;
  }
  return true;
}
