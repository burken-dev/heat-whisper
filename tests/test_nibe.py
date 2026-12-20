# tests/test_nibe.py — seam contract for the Nibe wire protocol extract.
# RED test for the lazy fix: Nibe quirks (5C framing, XOR CRC, C0 poll/write
# frames, 0x6D model parse, RMU fixed replies, <20000 write guard) must live in
# components/heatwhisper/nibe.h (no ESPHome deps, host-compilable) and
# heatwhisper.{h,cpp} must delegate to it.
import os
import subprocess
import tempfile

REPO = os.path.join(os.path.dirname(__file__), "..")
NIBE_H = os.path.join(REPO, "components", "heatwhisper", "nibe.h")

HARNESS = r"""
#include "nibe.h"
#include <cassert>
#include <cmath>
#include <cstdio>
#include <cstring>
using namespace esphome::heatwhisper::nibe;
int main() {
  // CRC vectors (see tests/vectors.py)
  uint8_t read[] = {0x5C,0x00,0xC0,0x69,0x02,0x44,0x9C,0x73};
  assert(calc_crc_5c(read) == 0x73);
  read[7] = 0x00;
  assert(calc_crc_5c(read) != 0x00);
  uint8_t wr[] = {192,107,6,115,176,1,0,0,0,111};
  assert(calc_crc_c0(wr) == 0x6F);
  // poll / write encoders
  uint8_t poll[6];
  encode_poll(40004, poll);
  uint8_t exp_poll[] = {0xC0,0x69,0x02,0x44,0x9C,0x73};
  assert(memcmp(poll, exp_poll, 6) == 0);
  uint8_t enc[10];
  encode_write(45171, 1, enc);
  assert(memcmp(enc, wr, 10) == 0);
  // writability guard (RMU range)
  assert(!is_writable(19999));
  assert(is_writable(20000));
  // model parse (0x6D announce payloads)
  uint8_t vvm[] = {0x5C,0x00,0x20,0x6D,0x0A,0x00,0x01,0x02,0x56,0x56,0x4D,0x20,0x35,0x30,0x30,0x1C};
  assert(parse_model(vvm, sizeof(vvm)) == "VVM500");
  uint8_t f750[] = {0x5C,0x00,0x20,0x6D,0x08,0x00,0x01,0x02,0x46,0x37,0x35,0x30,0x20,0x12};
  assert(parse_model(f750, sizeof(f750)) == "F750");
  // MODBUS40 v10 accessory version reply (0x0A, 0x00, 0x01)
  uint8_t rver[7], expver[] = {0xC0,0xEE,0x03,0x0A,0x00,0x01,0x26};
  build_modbus40_version(rver);
  assert(memcmp(rver, expver, 7) == 0);
  // extract_frame: 5C 5C 5C 5C across two slots (val1_hi=0x5C + reg 40028=0x9C5C)
  {
    // Unescaped: [5C 00 20 68 08 | 44 9C 00 5C | 5C 9C 7B 00 | CHK]
    // Wire:      [5C 00 20 68 0A | 44 9C 00 5C 5C | 5C 5C 9C 7B 00 | CHK]
    std::deque<uint8_t> rx4 = {0x5C, 0x00, 0x20, 0x68, 0x0A,
                               0x44, 0x9C, 0x00, 0x5C, 0x5C,
                               0x5C, 0x5C, 0x9C, 0x7B, 0x00, 0x00};
    rx4.back() = calc_crc_5c(std::vector<uint8_t>(rx4.begin(), rx4.end()).data());
    std::vector<uint8_t> out4;
    assert(extract_frame(rx4, &out4) == FrameStatus::FRAME_OK);
    assert(out4.size() == 14 && out4[4] == 8);
    SimpleRegMeta m1{1, 2, 0, 0};
    float v40004 = -1.0f, v40028 = -1.0f;
    int hits4 = 0;
    assert(decode_data_frame(out4.data(), (uint8_t) out4.size(),
                             [&](uint16_t a) -> const SimpleRegMeta * {
                               return (a == 40004 || a == 40028) ? &m1 : nullptr;
                             },
                             [&](uint16_t a, float v) {
                               hits4++;
                               if (a == 40004) v40004 = v;
                               if (a == 40028) v40028 = v;
                             }));
    assert(hits4 == 2 && v40004 == 23552.0f && v40028 == 123.0f);
  }
  // extract_frame: fused 0x06 + 5C 5C escape + C5 CRC + bad CRC + truncated
  {
    std::deque<uint8_t> rx = {0x06, 0x5C, 0x00, 0x20, 0x68, 0x05, 0x44, 0x9C, 0x5C, 0x5C, 0x00, 0x95};
    std::vector<uint8_t> out;
    assert(extract_frame(rx, &out) == FrameStatus::FRAME_OK);
    assert(rx.empty());
    assert(out.size() == 10 && out[4] == 4);
    SimpleRegMeta m40004{10, 3, -500, 500};
    int hits = 0; float val = 0;
    bool dec = decode_data_frame(out.data(), (uint8_t) out.size(),
                                 [&](uint16_t a) -> const SimpleRegMeta * { return a == 40004 ? &m40004 : nullptr; },
                                 [&](uint16_t a, float v) { hits++; assert(a == 40004); val = v; });
    assert(dec && hits == 1 && val > 9.19f && val < 9.21f);

    std::deque<uint8_t> bad = {0x5C, 0x00, 0x20, 0x68, 0x04, 0x44, 0x9C, 0x7D, 0x00, 0xFF};
    assert(extract_frame(bad, &out) == FrameStatus::BAD_CRC);
    std::deque<uint8_t> trunc = {0x5C, 0x00, 0x20, 0x68, 0x08, 0x44, 0x9C};
    assert(extract_frame(trunc, &out) == FrameStatus::NEED_MORE);
    assert(trunc.size() == 7);
    std::deque<uint8_t> overlen = {0x5C, 0x00, 0x20, 0x68, 0x81, 0x00};
    uint8_t blen = 0;
    assert(extract_frame(overlen, &out, &blen) == FrameStatus::BAD_LEN && blen == 0x81);
  }
  // s8 -128 (0x80) sign-extension boundary + s16 0x8000 & s32 0x80000000 unconnected sensor sentinels
  {
    SimpleRegMeta ms8{1, 1, 0, 0};
    uint8_t f_s8[] = {0x5C, 0x00, 0x20, 0x6A, 0x04, 0xA3, 0xB7, 0x80, 0x00, 0x00};
    f_s8[9] = calc_crc_5c(f_s8);
    float got_s8 = 0;
    assert(decode_data_frame(f_s8, sizeof(f_s8),
                             [&](uint16_t a) { return a == 47011 ? &ms8 : nullptr; },
                             [&](uint16_t, float v) { got_s8 = v; }));
    assert(got_s8 == -128.0f);

    SimpleRegMeta m40033{10, 3, 0, 0};
    uint8_t f_bt50[] = {0x5C, 0x00, 0x20, 0x6A, 0x04, 0x61, 0x9C, 0x00, 0x80, 0x00};
    f_bt50[9] = calc_crc_5c(f_bt50);
    bool called = false;
    float got_bt50 = 0.0f;
    bool dec = decode_data_frame(f_bt50, sizeof(f_bt50),
                                 [&](uint16_t a) { return a == 40033 ? &m40033 : nullptr; },
                                 [&](uint16_t, float v) { called = true; got_bt50 = v; });
    assert(dec && called && std::isnan(got_bt50));

    SimpleRegMeta m_s32{10, 5, 0, 0};
    uint8_t f_s32[] = {0x5C, 0x00, 0x20, 0x6A, 0x06, 0xEC, 0x9F, 0x00, 0x80, 0x00, 0x00, 0x00};
    f_s32[11] = calc_crc_5c(f_s32);
    bool called32 = false;
    float got_s32 = 0.0f;
    bool dec32 = decode_data_frame(f_s32, sizeof(f_s32),
                                   [&](uint16_t a) { return a == 40940 ? &m_s32 : nullptr; },
                                   [&](uint16_t, float v) { called32 = true; got_s32 = v; });
    assert(dec32 && called32 && std::isnan(got_s32));
  }
  printf("nibe harness ok\n");
  return 0;
}
"""


def _compile_and_run():
    d = os.path.join(REPO, "components", "heatwhisper")
    with tempfile.TemporaryDirectory() as td:
        src = os.path.join(td, "harness.cpp")
        exe = os.path.join(td, "harness")
        with open(src, "w") as fh:
            fh.write(HARNESS)
        p = subprocess.run(
            ["g++", "-std=c++17", "-Wall", "-Werror", src, "-o", exe, f"-I{d}"],
            capture_output=True, text=True)
        assert p.returncode == 0, f"compile failed:\n{p.stderr}"
        p = subprocess.run([exe], capture_output=True, text=True)
        assert p.returncode == 0, f"harness failed:\n{p.stdout}\n{p.stderr}"
        assert "nibe harness ok" in p.stdout


def test_nibe_header_compiles_and_passes_vectors():
    assert os.path.exists(NIBE_H), "components/heatwhisper/nibe.h missing"
    _compile_and_run()


def test_nibe_header_has_no_esphome_deps():
    src = open(NIBE_H).read()
    assert "esphome" not in src.lower() or "namespace esphome" in src
    for bad in ("UARTDevice", "ESP_LOG", "App.", "Component.h", "uart/uart.h"):
        assert bad not in src, f"nibe.h must stay host-compilable, found {bad}"


def test_heatwhisper_delegates_to_nibe():
    h = open(os.path.join(REPO, "components", "heatwhisper", "heatwhisper.h")).read()
    cpp = open(os.path.join(REPO, "components", "heatwhisper", "heatwhisper.cpp")).read()
    nibe_cpp = open(os.path.join(REPO, "components", "heatwhisper", "nibe_bus.cpp")).read()
    wq = open(os.path.join(REPO, "components", "heatwhisper", "write_queue.h")).read()
    assert '#include "nibe.h"' in h or '#include "nibe.h"' in cpp
    assert '#include "write_queue.h"' in h
    nibe_src = open(NIBE_H).read()
    assert "calc_crc_5c" in nibe_src
    for sym in ("nibe::encode_poll",
                "nibe::encode_write", "nibe::parse_model", "nibe::is_writable",
                "nibe::build_modbus40_version", "nibe::extract_frame", "nibe::decode_data_frame"):
        assert sym in (h + cpp + nibe_cpp + wq), f"heatwhisper must delegate to {sym}"
