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
  // RMU fixed replies (backend.js:283,293)
  uint8_t rver[7], expver[] = {0xC0,0xEE,0x03,0xEE,0x03,0x01,0xC1};
  build_rmu_version(rver);
  assert(memcmp(rver, expver, 7) == 0);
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
    wq = open(os.path.join(REPO, "components", "heatwhisper", "write_queue.h")).read()
    assert '#include "nibe.h"' in h or '#include "nibe.h"' in cpp
    assert '#include "write_queue.h"' in h
    nibe_src = open(NIBE_H).read()
    assert "calc_crc_5c" in nibe_src
    for sym in ("nibe::encode_poll",
                "nibe::encode_write", "nibe::parse_model", "nibe::is_writable",
                "nibe::build_rmu_version", "nibe::extract_frame", "nibe::decode_data_frame"):
        assert sym in (h + cpp + wq), f"heatwhisper must delegate to {sym}"
