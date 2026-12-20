# tests/test_nibe_replay.py — NIBE fixture schema validation and host C++ frame replay tests.
import glob
import json
import os
import subprocess
import tempfile

from tests.test_control_grant import STUBS as CONTROL_STUBS
from tests.test_runtime_catalog import COMPONENT_CPP_PATHS

REPO = os.path.join(os.path.dirname(__file__), "..")
COMP = os.path.join(REPO, "components", "heatwhisper")
FIXTURE_DIR = os.path.join(REPO, "tests", "fixtures", "nibe")
COMPAT_DOC = os.path.join(REPO, "docs", "nibe-compatibility.md")


def _fixtures():
    return sorted(glob.glob(os.path.join(FIXTURE_DIR, "*.json")))


def test_compatibility_matrix_keeps_pending_until_hardware_evidence():
    assert os.path.exists(os.path.join(FIXTURE_DIR, "README.md"))
    assert os.path.exists(COMPAT_DOC)
    doc = open(COMPAT_DOC, encoding="utf-8").read()
    for col in ("Model / Controller", "Pump Firmware", "Board", "HeatWhisper Version",
                "Read Status", "Write Status", "Evidence", "Tester / Date"):
        assert col in doc
    for line in doc.splitlines():
        if line.startswith("| `F750`") or line.startswith("| `F1255`"):
            assert "pending" in line and "verified" not in line.lower()


def test_fixture_schemas_are_strictly_labeled():
    files = _fixtures()
    assert files, "expected at least one fixture under tests/fixtures/nibe"
    for path in files:
        data = json.load(open(path, encoding="utf-8"))
        origin = data.get("origin")
        assert origin in ("synthetic", "hardware"), f"{path}: invalid origin {origin!r}"
        for key in ("model", "board", "pump_firmware", "heatwhisper_version"):
            assert data.get(key), f"{path}: missing required key {key}"
        if origin == "synthetic":
            assert data.get("synthetic") is True, f"{path}: synthetic fixture must set synthetic: true"
        else:
            assert data.get("synthetic") is not True, f"{path}: hardware fixture cannot set synthetic: true"
            assert data.get("capture_date") and data.get("tester"), f"{path}: hardware fixture needs capture_date and tester"

        frames = data.get("frames")
        assert isinstance(frames, list) and frames, f"{path}: frames must be non-empty list"
        for frame in frames:
            assert frame.get("direction") in ("pump_to_bridge", "bridge_to_pump")
            raw_bytes = bytes.fromhex(frame["raw"])
            assert raw_bytes
            assert isinstance(frame.get("expected"), dict)


def test_f750_synthetic_fixture_replay():
    fixture_path = os.path.join(FIXTURE_DIR, "f750_synthetic.json")
    data = json.load(open(fixture_path, encoding="utf-8"))
    assert data["origin"] == "synthetic" and data["synthetic"] is True

    frames = data["frames"]
    cpp_cases = []
    for frame in frames:
        raw = bytes.fromhex(frame["raw"])
        arr = ", ".join(f"0x{b:02X}" for b in raw)
        exp = frame["expected"]
        tx_raw = bytes.fromhex(exp.get("tx_hex", ""))
        tx_arr = ", ".join(f"0x{b:02X}" for b in tx_raw)
        decoded = exp.get("decoded", [])
        dec_addr = decoded[0]["addr"] if decoded else 0
        dec_val = decoded[0]["value"] if decoded else 0.0
        write_addr = exp.get("write_addr", 0)
        write_raw = exp.get("write_raw", 0)
        exp_model = exp.get("model", "")
        cpp_cases.append(
            f'    {{"{frame["name"]}", {{{arr}}}, "{exp["status"]}", "{exp_model}", '
            f'{dec_addr}, {dec_val}f, {write_addr}, {write_raw}, {{{tx_arr}}}}}'
        )

    harness = r"""
#include "heatwhisper.h"
#include "picker.h"
#include <cassert>
#include <cmath>
#include <cstdio>
#include <cstring>
#include <string>
#include <utility>
#include <vector>

using namespace esphome;
using namespace esphome::heatwhisper;

struct TestHW : HeatWhisperComponent {
  using HeatWhisperComponent::activate_model_;
  using HeatWhisperComponent::rx_;
  using HeatWhisperComponent::writes_;
  std::vector<std::pair<uint16_t, float>> observed;
  void on_value(uint16_t addr, float v) override {
    observed.push_back({addr, v});
    HeatWhisperComponent::on_value(addr, v);
  }
};

struct FrameCase {
  const char *name;
  std::vector<uint8_t> raw;
  const char *status;
  const char *model;
  uint16_t dec_addr;
  float dec_val;
  uint16_t write_addr;
  int32_t write_raw;
  std::vector<uint8_t> tx;
};

int main() {
  ControlGrant g{};
  g.version = kControlGrantVersion;
  g.protocol = 0;
  std::strncpy(g.confirmed_model, "F750", sizeof(g.confirmed_model) - 1);
  global_preferences->make_preference<ControlGrant>(HW_GRANT_TYPE, true).save(&g);

  TestHW hw;
  hw.set_api_provisioned_for_test(true);
  hw.set_model("F750");
  hw.setup();

  std::vector<FrameCase> cases = {
""" + ",\n".join(cpp_cases) + r"""
  };

  for (const auto &c : cases) {
    stub_rx_bytes = c.raw;
    stub_tx_bytes.clear();
    hw.observed.clear();

    if (c.write_addr != 0) {
      hw.queue_write(c.write_addr, c.write_raw);
      assert(hw.writes_.size() == 1);
    }

    // Verify extract_frame contract directly on bad/truncated status cases too.
    if (std::string(c.status) != "FRAME_OK") {
      std::deque<uint8_t> dq(c.raw.begin(), c.raw.end());
      std::vector<uint8_t> parsed;
      auto st = nibe::extract_frame(dq, &parsed);
      if (std::string(c.status) == "BAD_CRC") assert(st == nibe::FrameStatus::BAD_CRC);
      if (std::string(c.status) == "NEED_MORE") assert(st == nibe::FrameStatus::NEED_MORE);
    }

    hw.loop();
    assert(stub_tx_bytes == c.tx);
    if (c.model[0] != '\0') assert(hw.get_model() == c.model);
    if (c.dec_addr != 0) {
      assert(hw.observed.size() == 1);
      assert(hw.observed[0].first == c.dec_addr);
      assert(std::fabs(hw.observed[0].second - c.dec_val) < 0.01f);
    }
    if (std::string(c.status) != "FRAME_OK") {
      assert(hw.observed.empty());
      assert(stub_tx_bytes.empty());  // never send unsolicited NACK or stray bytes
    }
    hw.rx_.clear();
  }

  // Outside a 0x6B write slot, queued writes stay buffered (never spontaneously TX'd).
  hw.queue_write(47011, 6);
  stub_rx_bytes = {0x5C, 0x00, 0x20, 0x68, 0x04, 0x44, 0x9C, 0x7D, 0x00, 0xE9};
  stub_tx_bytes.clear();
  hw.loop();
  assert(stub_tx_bytes == std::vector<uint8_t>{0x06});  // ACK only, not write frame
  assert(hw.writes_.size() == 1);

  printf("nibe replay harness ok\n");
  return 0;
}
"""

    stubs = dict(CONTROL_STUBS)
    stubs["esphome/components/uart/uart.h"] = """\
#pragma once
#include <cstddef>
#include <cstdint>
#include <vector>
#include "esphome/core/hal.h"
namespace esphome {
inline std::vector<uint8_t> stub_rx_bytes;
inline std::vector<uint8_t> stub_tx_bytes;
namespace uart {
class UARTDevice {
 public:
  virtual ~UARTDevice() = default;
  void write_array(const uint8_t *data, size_t len) {
    stub_tx_bytes.insert(stub_tx_bytes.end(), data, data + len);
  }
  void flush() {}
  int available() { return stub_rx_bytes.empty() ? 0 : (int) stub_rx_bytes.size(); }
  bool read_byte(uint8_t *b) {
    if (stub_rx_bytes.empty()) return false;
    *b = stub_rx_bytes.front();
    stub_rx_bytes.erase(stub_rx_bytes.begin());
    return true;
  }
};
}  // namespace uart
}  // namespace esphome
"""
    with tempfile.TemporaryDirectory() as td:
        for rel, content in stubs.items():
            path = os.path.join(td, rel)
            os.makedirs(os.path.dirname(path), exist_ok=True)
            with open(path, "w") as fh:
                fh.write(content)
        src = os.path.join(td, "harness.cpp")
        exe = os.path.join(td, "harness")
        with open(src, "w") as fh:
            fh.write(harness)
        proc = subprocess.run(
            ["g++", "-std=c++17", "-Wall", "-Werror", "-DUSE_NETWORK",
             src, *COMPONENT_CPP_PATHS, "-o", exe, f"-I{td}", f"-I{COMP}"],
            capture_output=True, text=True)
        assert proc.returncode == 0, f"compile failed:\n{proc.stderr}"
        proc = subprocess.run([exe], capture_output=True, text=True)
        assert proc.returncode == 0, f"harness failed:\n{proc.stdout}\n{proc.stderr}"
        assert "nibe replay harness ok" in proc.stdout


def test_post_write_priority_readback_replay():
    harness = r"""
#include "heatwhisper.h"
#include "picker.h"
#include <cassert>
#include <cmath>
#include <cstdio>
#include <cstring>
#include <vector>

using namespace esphome;
using namespace esphome::heatwhisper;

struct TestHW : HeatWhisperComponent {
  using HeatWhisperComponent::rx_;
  using HeatWhisperComponent::writes_;
};

static std::vector<uint8_t> make_5c_frame(uint8_t cmd, const std::vector<uint8_t> &payload) {
  std::vector<uint8_t> f = {0x5C, 0x00, 0x20, cmd, (uint8_t) payload.size()};
  f.insert(f.end(), payload.begin(), payload.end());
  f.push_back(nibe::calc_crc_5c(f.data()));
  return f;
}

int main() {
  ControlGrant g{};
  g.version = kControlGrantVersion;
  g.protocol = 0;
  std::strncpy(g.confirmed_model, "F750", sizeof(g.confirmed_model) - 1);
  global_preferences->make_preference<ControlGrant>(HW_GRANT_TYPE, true).save(&g);

  TestHW hw;
  hw.set_api_provisioned_for_test(true);
  hw.set_model("F750");
  hw.setup();
  hw.set_poll_registers({40004, 40008, 40012});

  // Bring bus healthy with a real 0x68 frame for 40004.
  stub_rx_bytes = make_5c_frame(0x68, {0x44, 0x9C, 0x7D, 0x00});
  stub_tx_bytes.clear();
  hw.loop();
  assert(hw.bus_healthy());

  // Queue write 47011 = 5, send via 0x6B slot, then verify immediate 0x69 priority readback.
  hw.queue_write(47011, 5);
  assert(std::strcmp(hw.write_status_text(), "pending") == 0);

  stub_rx_bytes = make_5c_frame(0x6B, {});
  stub_tx_bytes.clear();
  hw.loop();
  uint8_t expected_write[10];
  nibe::encode_write(47011, 5, expected_write);
  assert(stub_tx_bytes == std::vector<uint8_t>(expected_write, expected_write + 10));
  assert(std::strcmp(hw.write_status_text(), "sent") == 0);

  // Next 0x69 slot must poll 47011 (priority) instead of 40004.
  stub_rx_bytes = make_5c_frame(0x69, {});
  stub_tx_bytes.clear();
  hw.loop();
  uint8_t expected_prio_poll[6];
  nibe::encode_poll(47011, expected_prio_poll);
  assert(stub_tx_bytes == std::vector<uint8_t>(expected_prio_poll, expected_prio_poll + 6));

  // Pump sends 0x6C write response (0x01 = accepted) -> status becomes "accepted".
  stub_rx_bytes = make_5c_frame(0x6C, {0x01});
  stub_tx_bytes.clear();
  hw.loop();
  assert(stub_tx_bytes == std::vector<uint8_t>{0x06});
  assert(std::strcmp(hw.write_status_text(), "accepted") == 0);

  // Pump answers with 47011 = 5 (raw 5, addr 47011 = 0xB7A3 LE).
  stub_rx_bytes = make_5c_frame(0x68, {0xA3, 0xB7, 0x05, 0x00});
  stub_tx_bytes.clear();
  hw.loop();
  assert(std::strcmp(hw.write_status_text(), "confirmed") == 0);

  // A 0x6C reject (0x00) immediately marks status "failed" (advance past 60s cooldown first).
  stub_millis += WriteQueue::kMinWriteIntervalMs;
  stub_rx_bytes = make_5c_frame(0x68, {0xA3, 0xB7, 0x05, 0x00});
  stub_tx_bytes.clear();
  hw.loop();
  hw.queue_write(47011, 7);
  stub_rx_bytes = make_5c_frame(0x6B, {});
  stub_tx_bytes.clear();
  hw.loop();
  assert(std::strcmp(hw.write_status_text(), "sent") == 0);
  stub_rx_bytes = make_5c_frame(0x6C, {0x00});
  stub_tx_bytes.clear();
  hw.loop();
  assert(stub_tx_bytes == std::vector<uint8_t>{0x06});
  assert(std::strcmp(hw.write_status_text(), "failed") == 0);
  // Drain priority poll generated by the rejected write so subsequent 0x69 tests round-robin.
  stub_rx_bytes = make_5c_frame(0x69, {});
  hw.loop();

  // Subsequent 0x69 resumes normal round-robin starting at 40004.
  stub_rx_bytes = make_5c_frame(0x69, {});
  stub_tx_bytes.clear();
  hw.loop();
  uint8_t expected_rr_poll[6];
  nibe::encode_poll(40004, expected_rr_poll);
  assert(stub_tx_bytes == std::vector<uint8_t>(expected_rr_poll, expected_rr_poll + 6));

  printf("priority readback replay ok\n");
  return 0;
}
"""
    stubs = dict(CONTROL_STUBS)
    stubs["esphome/components/uart/uart.h"] = """\
#pragma once
#include <cstddef>
#include <cstdint>
#include <vector>
#include "esphome/core/hal.h"
namespace esphome {
inline std::vector<uint8_t> stub_rx_bytes;
inline std::vector<uint8_t> stub_tx_bytes;
namespace uart {
class UARTDevice {
 public:
  virtual ~UARTDevice() = default;
  void write_array(const uint8_t *data, size_t len) {
    stub_tx_bytes.insert(stub_tx_bytes.end(), data, data + len);
  }
  void flush() {}
  int available() { return stub_rx_bytes.empty() ? 0 : (int) stub_rx_bytes.size(); }
  bool read_byte(uint8_t *b) {
    if (stub_rx_bytes.empty()) return false;
    *b = stub_rx_bytes.front();
    stub_rx_bytes.erase(stub_rx_bytes.begin());
    return true;
  }
};
}  // namespace uart
}  // namespace esphome
"""
    with tempfile.TemporaryDirectory() as td:
        for rel, content in stubs.items():
            path = os.path.join(td, rel)
            os.makedirs(os.path.dirname(path), exist_ok=True)
            with open(path, "w") as fh:
                fh.write(content)
        src = os.path.join(td, "harness.cpp")
        exe = os.path.join(td, "harness")
        with open(src, "w") as fh:
            fh.write(harness)
        proc = subprocess.run(
            ["g++", "-std=c++17", "-Wall", "-Werror", "-DUSE_NETWORK",
             src, *COMPONENT_CPP_PATHS, "-o", exe, f"-I{td}", f"-I{COMP}"],
            capture_output=True, text=True)
        assert proc.returncode == 0, f"compile failed:\n{proc.stderr}"
        proc = subprocess.run([exe], capture_output=True, text=True)
        assert proc.returncode == 0, f"harness failed:\n{proc.stdout}\n{proc.stderr}"
        assert "priority readback replay ok" in proc.stdout
