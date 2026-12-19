// components/heatwhisper/nibe.h — Nibe wire quirks, no ESPHome deps.
// ponytail: host-compilable seam; brand #2 gets its own header behind a Bus
// interface, this file stays untouched. Verbatim logic moved from
// heatwhisper.{h,cpp} so behavior is identical.
#pragma once
#include <algorithm>
#include <cmath>
#include <deque>
#include <limits>
#include <stddef.h>
#include <stdint.h>
#include <string>
#include <utility>
#include <vector>
namespace esphome {
namespace heatwhisper {
namespace nibe {
// 5C-framed pump frames [5C,X,ADDR,CMD,LEN,DATA,CHK], LEN at [4].
inline uint8_t calc_crc_5c(const uint8_t *d) {
  uint8_t c = 0;
  for (int i = 2; i < d[4] + 5; i++) c ^= d[i];
  return c;
}
// C0-framed slave frames [C0,CMD,LEN,DATA,CHK], LEN at [2].
inline uint8_t calc_crc_c0(const uint8_t *d) {
  uint8_t c = 0;
  for (int i = 0; i < d[2] + 3; i++) c ^= d[i];
  return c;
}
// 1xxxx range is read-only on the wire; writes are dropped.
inline bool is_writable(uint16_t addr) { return addr >= 20000; }
// C0 69 02 lo hi CRC — answer to a 0x69 read-poll slot.
inline void encode_poll(uint16_t addr, uint8_t out[6]) {
  out[0] = 0xC0;
  out[1] = 0x69;
  out[2] = 0x02;
  out[3] = (uint8_t)(addr & 0xFF);
  out[4] = (uint8_t)(addr >> 8);
  out[5] = calc_crc_c0(out);
}
// C0 6B 06 lo hi raw[4] CRC — answer to a 0x6B write-poll slot.
inline void encode_write(uint16_t addr, int32_t raw, uint8_t out[10]) {
  out[0] = 0xC0;
  out[1] = 0x6B;
  out[2] = 0x06;
  out[3] = (uint8_t)(addr & 0xFF);
  out[4] = (uint8_t)(addr >> 8);
  out[5] = (uint8_t)(raw & 0xFF);
  out[6] = (uint8_t)((raw >> 8) & 0xFF);
  out[7] = (uint8_t)((raw >> 16) & 0xFF);
  out[8] = (uint8_t)((raw >> 24) & 0xFF);
  out[9] = calc_crc_c0(out);
}
// Model bytes at f[8..n-2] of a 0x6D announcement (cf. index.js slice).
inline std::string parse_model(const uint8_t *f, size_t n) {
  std::string model;
  if (n > 9) {
    model.assign((const char *)(f + 8), n - 9);
    auto sp = model.find(' ');
    if (sp != std::string::npos) {
      std::string first = model.substr(0, sp);
      if (first == "VVM" || first == "SMO" || first == "Tehowatti" || first == "STAR") {
        auto sp2 = model.find(' ', sp + 1);
        std::string second = model.substr(sp + 1, sp2 == std::string::npos ? sp2 : sp2 - sp - 1);
        model = second.empty() ? first : first + second;
      } else {
        model.erase(sp);
      }
    }
    auto cut = model.find_first_of("-,");
    if (cut != std::string::npos) model.erase(cut);
  }
  return model;
}
// MODBUS40 v10 accessory version reply on 0x20 0xEE (version=10, slave_addr=1).
inline void build_modbus40_version(uint8_t out[7]) {
  out[0] = 0xC0;
  out[1] = 0xEE;
  out[2] = 0x03;
  out[3] = 0x0A;
  out[4] = 0x00;
  out[5] = 0x01;
  out[6] = calc_crc_c0(out);  // == 0x26
}

enum class FrameStatus : uint8_t { NEED_MORE = 0, FRAME_OK, BAD_LEN, BAD_CRC };

// Extract and unescape the next 5C frame from rx without emitting any NACK.
inline FrameStatus extract_frame(std::deque<uint8_t> &rx, std::vector<uint8_t> *out,
                                 uint8_t *bad_len = nullptr, uint8_t *calc_crc_out = nullptr,
                                 uint8_t *wire_crc_out = nullptr,
                                 std::vector<uint8_t> *bad_frame_out = nullptr) {
  for (;;) {
    if (rx.size() >= 2 && rx[0] == 0x06 && rx[1] == 0x5C) rx.erase(rx.begin());
    auto it = std::find(rx.begin(), rx.end(), 0x5C);
    if (it == rx.end()) {
      rx.clear();
      return FrameStatus::NEED_MORE;
    }
    if (it != rx.begin()) rx.erase(rx.begin(), it);
    if (rx.size() < 5) return FrameStatus::NEED_MORE;
    if (rx[1] != 0x00) {
      rx.erase(rx.begin());
      continue;
    }
    uint8_t len = rx[4];
    if (len > 128) {
      if (bad_len != nullptr) *bad_len = len;
      rx.erase(rx.begin());
      return FrameStatus::BAD_LEN;
    }
    if (rx.size() < (size_t) len + 6) return FrameStatus::NEED_MORE;
    std::vector<uint8_t> f(rx.begin(), rx.begin() + len + 6);
    uint8_t calc = calc_crc_5c(f.data());
    uint8_t wire_crc = f[len + 5];
    if (calc != wire_crc && !(wire_crc == 0xC5 && calc == 0x5C)) {
      if (calc_crc_out != nullptr) *calc_crc_out = calc;
      if (wire_crc_out != nullptr) *wire_crc_out = wire_crc;
      if (bad_frame_out != nullptr) *bad_frame_out = std::move(f);
      rx.erase(rx.begin());
      return FrameStatus::BAD_CRC;
    }
    rx.erase(rx.begin(), rx.begin() + len + 6);
    for (size_t i = 5; i + 1 < f.size() - 1;) {  // ponytail: 5C 5C escape, backend.js:169-184
      if (f[i] == 0x5C && f[i + 1] == 0x5C) {
        f.erase(f.begin() + i);
        f[4]--;
      }
      i++;
    }
    if (f.size() != (size_t) f[4] + 6) continue;
    f[f[4] + 5] = calc_crc_5c(f.data());
    if (out != nullptr) *out = std::move(f);
    return FrameStatus::FRAME_OK;
  }
}

struct SimpleRegMeta {
  int16_t factor{1};
  uint8_t size{3};  // matches SIZE_CODES: u8=0, s8=1, u16=2, s16=3, u32=4, s32=5
  int32_t min{0};
  int32_t max{0};
};

// NIBE hardware sentinel for unconnected/invalid signed probes (e.g. BT50 40033 = -3276.8°C).
inline bool is_unconnected_sentinel(uint8_t size_code, uint32_t raw_bits) {
  return (size_code == 3 && (raw_bits & 0xFFFFu) == 0x8000u) ||
         (size_code == 5 && raw_bits == 0x80000000u);
}

// Decode NIBE 0x68/0x6A/0x62 payload entries using caller-supplied metadata lookup.
template <typename LookupFn, typename EmitFn>
inline bool decode_data_frame(const uint8_t *f, uint8_t n, LookupFn lookup_meta, EmitFn emit) {
  if (f == nullptr || n < 6) return false;
  bool decoded = false;
  for (uint8_t i = 5; i + 3 < n - 1;) {
    uint16_t addr = (uint16_t)(f[i] | ((uint16_t) f[i + 1] << 8));
    const auto *reg = lookup_meta(addr);
    if (reg == nullptr) {
      i += 4;
      continue;
    }
    bool wide = (reg->size == 4 || reg->size == 5);
    uint8_t need = wide ? (f[3] == 0x68 ? 8 : 6) : 4;
    if (i + need > n - 1) break;
    float v;
    if (!wide) {
      uint16_t w = (uint16_t)(f[i + 2] | ((uint16_t) f[i + 3] << 8));
      if (is_unconnected_sentinel(reg->size, w)) {
        i += need;
        emit(addr, std::numeric_limits<float>::quiet_NaN());
        decoded = true;
        continue;
      }
      int32_t raw = w;
      if (reg->size == 1) {  // s8 fixup matches reference
        if (raw >= 128 && raw < 32768) raw -= 256;
        else if (raw >= 32768) raw -= 65536;
      } else if (reg->size == 3) {  // s16
        if (w >= 32768) raw -= 65536;
      }
      v = reg->factor ? (float) raw / reg->factor : (float) raw;
    } else {
      uint32_t u = (f[3] == 0x68)
          ? ((uint32_t) f[i + 2] | ((uint32_t) f[i + 3] << 8) | ((uint32_t) f[i + 6] << 16) |
             ((uint32_t) f[i + 7] << 24))
          : ((uint32_t) f[i + 4] | ((uint32_t) f[i + 5] << 8) | ((uint32_t) f[i + 2] << 16) |
             ((uint32_t) f[i + 3] << 24));
      if (is_unconnected_sentinel(reg->size, u)) {
        i += need;
        emit(addr, std::numeric_limits<float>::quiet_NaN());
        decoded = true;
        continue;
      }
      v = (reg->size == 5)
          ? (reg->factor ? (float) (int32_t) u / reg->factor : (float) (int32_t) u)
          : (reg->factor ? (float) u / reg->factor : (float) u);
    }
    i += need;
    if ((reg->min != 0 || reg->max != 0) && reg->factor &&
        (v > (float) reg->max / reg->factor || v < (float) reg->min / reg->factor))
      continue;
    emit(addr, v);
    decoded = true;
  }
  return decoded;
}
}  // namespace nibe
}  // namespace heatwhisper
}  // namespace esphome
