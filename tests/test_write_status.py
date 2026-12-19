# tests/test_write_status.py — host tests for truthful write lifecycle reporting
# and readback-only control state. The component harness executes the real
# queue, transport paths, authorization, and entity fan-out against ESPHome stubs.
import os
import subprocess
import tempfile

import yaml

from tests.test_runtime_catalog import STUBS as BASE_STUBS

REPO = os.path.join(os.path.dirname(__file__), "..")
COMP = os.path.join(REPO, "components", "heatwhisper")
STATUS_H = os.path.join(COMP, "write_status.h")

STATUS_HARNESS = r"""
#include "write_status.h"
#include <cassert>
#include <cstdint>
#include <cstdio>
using namespace esphome::heatwhisper;

int main() {
  WriteStatusTracker status;
  assert(status.status() == WriteStatus::NONE);
  assert(status.addr() == 0);

  status.begin(47011, 5);
  assert(status.status() == WriteStatus::PENDING);
  assert(status.addr() == 47011);
  status.confirmed(47011, 5);  // a readback before TX is not confirmation
  assert(status.status() == WriteStatus::PENDING);

  status.sent(1000, 60000);
  assert(status.status() == WriteStatus::SENT);
  status.confirmed(47041, 5);  // different register
  assert(status.status() == WriteStatus::SENT);
  status.confirmed(47011, 2);  // old/rejected raw value
  assert(status.status() == WriteStatus::SENT);
  status.accepted(1500, 60000);
  assert(status.status() == WriteStatus::ACCEPTED);
  status.confirmed(47011, 2);
  assert(status.status() == WriteStatus::ACCEPTED);
  status.confirmed(47011, 5);
  assert(status.status() == WriteStatus::CONFIRMED);
  status.tick(100000);
  assert(status.status() == WriteStatus::CONFIRMED);
  status.failed();
  assert(status.status() == WriteStatus::CONFIRMED);

  // Timeout transitions SENT and ACCEPTED to FAILED, including uint32_t rollover.
  status.begin(47011, 5);
  status.sent(UINT32_MAX - 100, 1000);
  status.tick(898);
  assert(status.status() == WriteStatus::SENT);
  status.tick(899);
  assert(status.status() == WriteStatus::FAILED);

  status.begin(47011, 5);
  status.sent(1000, 1000);
  status.accepted(2000, 1000);
  status.tick(2999);
  assert(status.status() == WriteStatus::ACCEPTED);
  status.tick(3000);
  assert(status.status() == WriteStatus::FAILED);

  // One-shot command (match_value = false) confirms on readback regardless of value.
  status.begin(45171, 1, false);
  status.sent(1000, 60000);
  status.confirmed(45171, 0);
  assert(status.status() == WriteStatus::CONFIRMED);

  status.begin(47370, 1);
  status.failed();
  assert(status.status() == WriteStatus::FAILED);
  assert(status.addr() == 47370);
  status.confirmed(47370, 1);  // a late readback cannot rewrite a terminal failure
  assert(status.status() == WriteStatus::FAILED);

  printf("write status harness ok\n");
  return 0;
}
"""

HELPERS_STUB = r"""
#pragma once
#include <cstddef>
#include <cstdint>
#include <vector>
namespace esphome {
template <typename T>
class FixedVector {
 public:
  void init(size_t n) { v_.reserve(n); }
  void push_back(const T &x) { v_.push_back(x); }
  const std::vector<T> &values() const { return v_; }
 private:
  std::vector<T> v_;
};
inline uint32_t fnv1_hash_object_id(const char *str, size_t len) {
  uint32_t h = 2166136261UL;
  for (size_t i = 0; i < len; i++) { h ^= (uint8_t) str[i]; h *= 16777619UL; }
  return h;
}
}  // namespace esphome
"""

NUMBER_STUB = r"""
#pragma once
#include <cmath>
namespace esphome {
namespace number {
class NumberTraits {
 public:
  void set_min_value(float) {}
  void set_max_value(float) {}
  void set_step(float) {}
};
class Number {
 public:
  virtual ~Number() = default;
  NumberTraits traits;
  float state{NAN};
  int publish_count{0};
  void publish_state(float value) { state = value; publish_count++; }
  virtual void control(float) {}
};
}  // namespace number
}  // namespace esphome
"""

SELECT_STUB = r"""
#pragma once
#include <algorithm>
#include <cstddef>
#include <optional>
#include <string>
#include <vector>
#include "esphome/core/helpers.h"
namespace esphome {
namespace select {
class SelectTraits {
 public:
  void set_options(const FixedVector<const char *> &opts) {
    for (const char *opt : opts.values()) options_.emplace_back(opt);
  }
  std::vector<std::string> options_;
};
class Select {
 public:
  virtual ~Select() = default;
  SelectTraits traits;
  size_t state_index{0};
  int publish_count{0};
  void publish_state(size_t index) { state_index = index; publish_count++; }
  void publish_state(const std::string &value) {
    auto it = std::find(traits.options_.begin(), traits.options_.end(), value);
    if (it != traits.options_.end()) state_index = it - traits.options_.begin();
    publish_count++;
  }
  std::optional<size_t> index_of(const std::string &value) {
    auto it = std::find(traits.options_.begin(), traits.options_.end(), value);
    if (it == traits.options_.end()) return std::nullopt;
    return (size_t)(it - traits.options_.begin());
  }
  virtual void control(const std::string &) {}
};
}  // namespace select
}  // namespace esphome
"""

SWITCH_STUB = r"""
#pragma once
namespace esphome {
namespace switch_ {
class Switch {
 public:
  virtual ~Switch() = default;
  bool state{false};
  int publish_count{0};
  void publish_state(bool value) { state = value; publish_count++; }
  virtual void write_state(bool) {}
};
}  // namespace switch_
}  // namespace esphome
"""

UART_STUB = r"""
#pragma once
#include <cstddef>
#include <cstdint>
#include <vector>
#include "esphome/core/hal.h"
namespace esphome {
inline std::vector<uint8_t> stub_tx_bytes;
namespace uart {
class UARTDevice {
 public:
  virtual ~UARTDevice() = default;
  void write_array(const uint8_t *data, size_t len) {
    stub_tx_bytes.insert(stub_tx_bytes.end(), data, data + len);
  }
  void flush() {}
  int available() { return 0; }
  bool read_byte(uint8_t *) { return false; }
};
}  // namespace uart
}  // namespace esphome
"""

COMPONENT_HARNESS = r"""
#include "heatwhisper.cpp"
#include <cassert>
#include <cstdio>
#include <cstring>

using namespace esphome;
using namespace esphome::heatwhisper;

struct TestHW : HeatWhisperComponent {
  using HeatWhisperComponent::activate_model_;
  using HeatWhisperComponent::grant_;
  using HeatWhisperComponent::grant_present_;
  using HeatWhisperComponent::on_frame_;
  using HeatWhisperComponent::on_modbus_frame_;
  using HeatWhisperComponent::pending_;
  using HeatWhisperComponent::pending_addr_;
  using HeatWhisperComponent::pending_fc_;
  using HeatWhisperComponent::poll_idx_;
  using HeatWhisperComponent::poll_one_;
  using HeatWhisperComponent::polled_;
  using HeatWhisperComponent::priority_polls_;
  using HeatWhisperComponent::record_bus_success_;
  using HeatWhisperComponent::retry_;
  using HeatWhisperComponent::writes_;
};

static void enable_control(TestHW &hw, bool modbus) {
  stub_millis = 1000;
  stub_tx_bytes.clear();
  hw.set_api_provisioned_for_test(true);
  hw.set_protocol_is_modbus(modbus);
  assert(hw.activate_model_("F750"));
  hw.grant_ = ControlGrant{};
  hw.grant_.version = kControlGrantVersion;
  hw.grant_.protocol = modbus ? 1 : 0;
  std::strncpy(hw.grant_.confirmed_model, "F750", sizeof(hw.grant_.confirmed_model) - 1);
  hw.grant_present_ = true;
  hw.record_bus_success_();
  assert(hw.security_mode() == SecurityMode::CONTROL);
  assert(hw.register_write_allowed(47011));
}

static void send_nibe_write(TestHW &hw) {
  std::vector<uint8_t> slot = {0x5C, 0x00, 0x20, 0x6B, 0x00, 0x00};
  slot.back() = nibe::calc_crc_5c(slot.data());
  stub_tx_bytes.clear();
  hw.on_frame_(slot.data(), (uint8_t)slot.size());
  assert(stub_tx_bytes.size() == 10);
}

static void append_crc(std::vector<uint8_t> &frame) {
  uint16_t crc = HeatWhisperComponent::crc16_modbus(frame.data(), frame.size() - 2);
  frame[frame.size() - 2] = crc & 0xFF;
  frame[frame.size() - 1] = crc >> 8;
}

static void assert_text(const TestHW &hw, const char *expected) {
  assert(std::strcmp(hw.write_status_text(), expected) == 0);
}

int main() {
  // NIBE: enqueue, TX, unrelated readback, then matching register readback.
  {
    TestHW hw;
    enable_control(hw, false);
    assert_text(hw, "none");
    assert(hw.last_write_addr() == 0);
    hw.queue_write(47011, 5);
    assert(hw.writes_.size() == 1);
    assert(hw.last_write_addr() == 47011);
    assert_text(hw, "pending");
    send_nibe_write(hw);
    assert(hw.writes_.empty());
    assert_text(hw, "sent");
    hw.on_value(47041, 0.0f);
    assert_text(hw, "sent");
    hw.on_value(47011, 2.0f);  // stale/mismatched readback does not confirm
    assert_text(hw, "sent");
    hw.on_value(47011, 5.0f);
    assert_text(hw, "confirmed");

    // Unconfirmed NIBE write times out to FAILED after kWriteConfirmTimeoutMs.
    hw.queue_write(47011, 6);
    send_nibe_write(hw);
    assert_text(hw, "sent");
    stub_millis += kWriteConfirmTimeoutMs;
    hw.loop();
    assert_text(hw, "failed");
    stub_millis += 1000;
    hw.on_value(47011, 6.0f);  // restore healthy bus & verify terminal failure stays failed
    assert_text(hw, "failed");

    // NIBE 0x6C write response: 0x01 transitions SENT -> ACCEPTED, 0x00 transitions SENT -> FAILED
    // and leaves last_raw_ unchanged so the same value can be retried cleanly.
    hw.queue_write(47011, 7);
    send_nibe_write(hw);
    assert_text(hw, "sent");
    std::vector<uint8_t> wr_ok = {0x5C, 0x00, 0x20, 0x6C, 0x01, 0x01, 0x00};
    wr_ok.back() = nibe::calc_crc_5c(wr_ok.data());
    stub_tx_bytes.clear();
    hw.on_frame_(wr_ok.data(), (uint8_t) wr_ok.size());
    assert(stub_tx_bytes == std::vector<uint8_t>{0x06});
    assert_text(hw, "accepted");
    hw.on_value(47011, 7.0f);
    assert_text(hw, "confirmed");

    hw.queue_write(47011, 8);
    send_nibe_write(hw);
    assert_text(hw, "sent");
    std::vector<uint8_t> wr_rej = {0x5C, 0x00, 0x20, 0x6C, 0x01, 0x00, 0x00};
    wr_rej.back() = nibe::calc_crc_5c(wr_rej.data());
    stub_tx_bytes.clear();
    hw.on_frame_(wr_rej.data(), (uint8_t) wr_rej.size());
    assert(stub_tx_bytes == std::vector<uint8_t>{0x06});
    assert_text(hw, "failed");
    // Retry of rejected value 8 must enqueue (pop_sent did not poison last_raw_).
    hw.queue_write(47011, 8);
    assert(hw.writes_.size() == 1);
    send_nibe_write(hw);
    hw.on_value(47011, 8.0f);
    assert_text(hw, "confirmed");
  }

  // Modbus: ACK is acceptance, not readback confirmation.
  {
    TestHW hw;
    enable_control(hw, true);
    hw.queue_write(47011, 5);
    assert_text(hw, "pending");
    hw.poll_one_();
    assert(hw.pending_ && hw.pending_fc_ == 6);
    assert(stub_tx_bytes.size() == 8);
    assert_text(hw, "sent");
    std::vector<uint8_t> ack(stub_tx_bytes.begin(), stub_tx_bytes.begin() + 6);
    ack.resize(8);
    append_crc(ack);
    hw.on_modbus_frame_(ack.data(), ack.size());
    assert(!hw.pending_ && hw.writes_.empty());
    assert_text(hw, "accepted");
    hw.on_value(47041, 0.0f);
    assert_text(hw, "accepted");
    hw.on_value(47011, 2.0f);  // old/rejected readback does not confirm
    assert_text(hw, "accepted");
    hw.on_value(47011, 5.0f);
    assert_text(hw, "confirmed");
  }

  // One-shot alarm reset (dedupe=false) confirms on readback even if 45171 reads 0.
  {
    TestHW hw;
    enable_control(hw, false);
    assert(hw.request_alarm_reset());
    assert_text(hw, "pending");
    send_nibe_write(hw);
    assert_text(hw, "sent");
    hw.on_value(45171, 0.0f);
    assert_text(hw, "confirmed");
  }

  // Exceptions remain retryable, then become FAILED when retries are exhausted.
  {
    TestHW hw;
    enable_control(hw, true);
    hw.queue_write(47011, 5);
    hw.poll_one_();
    for (int attempt = 0; attempt < 3; attempt++) {
      if (attempt != 0) hw.poll_one_();
      std::vector<uint8_t> exception = {1, 0x86, 2, 0, 0};
      append_crc(exception);
      hw.on_modbus_frame_(exception.data(), exception.size());
      if (attempt < 2) assert_text(hw, "sent");
    }
    assert(hw.writes_.empty());
    assert_text(hw, "failed");
  }

  // Three unanswered transmissions exhaust the existing retry budget.
  {
    TestHW hw;
    enable_control(hw, true);
    hw.queue_write(47011, 5);
    hw.poll_one_();
    for (int attempt = 0; attempt < 2; attempt++) {
      stub_millis += 5000;
      hw.poll_one_();
      assert_text(hw, "sent");
    }
    stub_millis += 5000;
    hw.poll_one_();
    assert(hw.writes_.empty());
    assert_text(hw, "failed");
  }

  // Number/select/switch handlers queue desired values but never publish them;
  // only the pump readback changes the observed entity state.
  {
    TestHW hw;
    enable_control(hw, false);

    HeatWhisperNumber number;
    number.set_parent(&hw);
    number.set_register(47011);
    hw.add_number(&number);
    number.state = 2.0f;
    number.control(5.0f);
    assert(hw.writes_.size() == 1 && hw.writes_.front().raw == 5);
    assert(number.publish_count == 0 && number.state == 2.0f);
    send_nibe_write(hw);
    assert(number.publish_count == 0 && number.state == 2.0f);
    hw.on_value(47011, 5.0f);
    assert(number.publish_count == 1 && number.state == 5.0f);

    HeatWhisperSelect select;
    select.set_parent(&hw);
    select.set_register(47041);
    select.set_mapping({0, 1, 2});
    select.set_labels({"Off", "Auto", "On"});
    hw.add_select(&select);
    select.control("On");
    assert(hw.writes_.size() == 1 && hw.writes_.front().raw == 2);
    assert(select.publish_count == 0 && select.state_index == 0);
    send_nibe_write(hw);
    assert(select.publish_count == 0 && select.state_index == 0);
    hw.on_value(47041, 2.0f);
    assert(select.publish_count == 1 && select.state_index == 2);

    HeatWhisperSwitch sw;
    sw.set_parent(&hw);
    sw.set_register(47370);
    hw.add_switch(&sw);
    sw.write_state(true);
    assert(hw.writes_.size() == 1 && hw.writes_.front().raw == 1);
    assert(sw.publish_count == 0 && !sw.state);
    send_nibe_write(hw);
    assert(sw.publish_count == 0 && !sw.state);
    hw.on_value(47370, 1.0f);
    assert(sw.publish_count == 1 && sw.state);
  }

  // Zero-alloc NIBE 0x69 round-robin over polled_, empty-poll fallback, and post-write priority_reads_.
  {
    TestHW hw;
    enable_control(hw, false);
    std::vector<uint8_t> poll_slot = {0x5C, 0x00, 0x20, 0x69, 0x00, 0x00};
    poll_slot.back() = nibe::calc_crc_5c(poll_slot.data());

    // Empty polled_ emits the 4-byte empty poll frame.
    stub_tx_bytes.clear();
    hw.on_frame_(poll_slot.data(), (uint8_t)poll_slot.size());
    assert((stub_tx_bytes == std::vector<uint8_t>{0xC0, 0x69, 0x00, 0xA9}));

    // With polled_ populated, 0x69 cycles round-robin without altering polled_.
    hw.set_poll_registers({40004, 40008, 40004});
    assert(hw.polled_.size() == 2);
    uint8_t p1[6], p2[6], p3[6], p4[6];
    nibe::encode_poll(40004, p1);
    nibe::encode_poll(40008, p2);
    nibe::encode_poll(47011, p3);
    nibe::encode_poll(48132, p4);

    stub_tx_bytes.clear();
    hw.on_frame_(poll_slot.data(), (uint8_t)poll_slot.size());
    assert(stub_tx_bytes == std::vector<uint8_t>(p1, p1 + 6));
    assert(hw.poll_idx_ == 1);

    // Back-to-back 0x6B writes push both addresses into priority_polls_, and enqueueing the second
    // write while the first is SENT does not clobber the first write's SENT diagnostic.
    hw.queue_write(47011, 5);
    send_nibe_write(hw);
    assert(hw.priority_polls_.size() == 1 && hw.priority_polls_.front() == 47011);
    hw.queue_write(48132, 2);
    assert_text(hw, "sent");
    assert(hw.last_write_addr() == 47011);
    send_nibe_write(hw);
    assert(hw.priority_polls_.size() == 2);

    stub_tx_bytes.clear();
    hw.on_frame_(poll_slot.data(), (uint8_t)poll_slot.size());
    assert(stub_tx_bytes == std::vector<uint8_t>(p3, p3 + 6));
    stub_tx_bytes.clear();
    hw.on_frame_(poll_slot.data(), (uint8_t)poll_slot.size());
    assert(stub_tx_bytes == std::vector<uint8_t>(p4, p4 + 6));
    assert(hw.priority_polls_.empty());
    assert(hw.poll_idx_ == 1);

    // Subsequent 0x69 resumes normal round-robin at index 1 (40008), then wraps to 40004.
    stub_tx_bytes.clear();
    hw.on_frame_(poll_slot.data(), (uint8_t)poll_slot.size());
    assert(stub_tx_bytes == std::vector<uint8_t>(p2, p2 + 6));
    assert(hw.poll_idx_ == 0);
  }

  // Event-driven Last Write Register & Status diagnostic sensors publish on change only.
  {
    TestHW hw;
    esphome::sensor::Sensor reg_sen;
    esphome::text_sensor::TextSensor status_sen;
    hw.set_last_write_register_sensor(&reg_sen);
    hw.set_last_write_status_sensor(&status_sen);
    hw.set_api_provisioned_for_test(true);
    hw.set_model("F750");
    hw.setup();
    assert(reg_sen.publish_count == 1 && reg_sen.state == 0.0f);
    assert(status_sen.publish_count == 1 && status_sen.state == "none");

    // Idle loop ticks must not re-publish unchanged diagnostics.
    hw.loop();
    hw.loop();
    assert(reg_sen.publish_count == 1);
    assert(status_sen.publish_count == 1);

    hw.grant_ = ControlGrant{};
    hw.grant_.version = kControlGrantVersion;
    hw.grant_.protocol = 0;
    std::strncpy(hw.grant_.confirmed_model, "F750", sizeof(hw.grant_.confirmed_model) - 1);
    hw.grant_present_ = true;
    hw.record_bus_success_();

    hw.queue_write(47011, 5);
    assert(reg_sen.publish_count == 2 && reg_sen.state == 47011.0f);
    assert(status_sen.publish_count == 2 && status_sen.state == "pending");

    // Same-register coalesced write updates neither addr nor status text, so no redundant publish.
    hw.queue_write(47011, 6);
    assert(reg_sen.publish_count == 2);
    assert(status_sen.publish_count == 2);

    send_nibe_write(hw);
    assert(reg_sen.publish_count == 2);
    assert(status_sen.publish_count == 3 && status_sen.state == "sent");

    hw.on_value(47011, 6.0f);
    assert(reg_sen.publish_count == 2);
    assert(status_sen.publish_count == 4 && status_sen.state == "confirmed");

    // Timeout failure pushes "failed" immediately from loop().
    hw.queue_write(47041, 1);
    assert(reg_sen.publish_count == 3 && reg_sen.state == 47041.0f);
    assert(status_sen.publish_count == 5 && status_sen.state == "pending");
    send_nibe_write(hw);
    assert(status_sen.publish_count == 6 && status_sen.state == "sent");
    stub_millis += kWriteConfirmTimeoutMs;
    hw.loop();
    assert(reg_sen.publish_count == 3);
    assert(status_sen.publish_count == 7 && status_sen.state == "failed");
  }

  printf("write status component harness ok\n");
  return 0;
}
"""


def _compile_and_run(source, includes, executable_name):
    with tempfile.TemporaryDirectory() as td:
        for rel, content in includes.items():
            path = os.path.join(td, rel)
            os.makedirs(os.path.dirname(path), exist_ok=True)
            with open(path, "w") as fh:
                fh.write(content)
        src = os.path.join(td, "harness.cpp")
        exe = os.path.join(td, executable_name)
        with open(src, "w") as fh:
            fh.write(source)
        proc = subprocess.run(
            ["g++", "-std=c++17", "-Wall", "-Werror", src, "-o", exe,
             f"-I{td}", f"-I{COMP}"],
            capture_output=True, text=True,
        )
        assert proc.returncode == 0, f"compile failed:\n{proc.stderr}"
        proc = subprocess.run([exe], capture_output=True, text=True)
        assert proc.returncode == 0, f"harness failed:\n{proc.stdout}\n{proc.stderr}"


def test_write_status_state_machine():
    assert os.path.exists(STATUS_H), "components/heatwhisper/write_status.h missing"
    _compile_and_run(STATUS_HARNESS, {}, "write_status")


def test_component_write_lifecycle_and_readback_only_controls():
    stubs = dict(BASE_STUBS)
    stubs["esphome/core/helpers.h"] = HELPERS_STUB
    stubs["esphome/components/number/number.h"] = NUMBER_STUB
    stubs["esphome/components/select/select.h"] = SELECT_STUB
    stubs["esphome/components/switch/switch.h"] = SWITCH_STUB
    stubs["esphome/components/uart/uart.h"] = UART_STUB
    _compile_and_run(COMPONENT_HARNESS, stubs, "write_status_component")


def test_ha_write_diagnostics_expose_status_and_register():
    with open(os.path.join(REPO, "packages", "base.yaml")) as fh:
        config = yaml.safe_load(fh)
    assert config["heatwhisper"]["last_write_register_id"] == "heatwhisper_last_write_register"
    assert config["heatwhisper"]["last_write_status_id"] == "heatwhisper_last_write_status"
    status = next(item for item in config["text_sensor"]
                  if item.get("id") == "heatwhisper_last_write_status")
    register = next(item for item in config["sensor"]
                    if item.get("id") == "heatwhisper_last_write_register")
    assert status["platform"] == "template"
    assert status["lambda"] == "return id(heatwhisper_bridge).write_status_text();"
    assert status["update_interval"] == "never"
    assert register["platform"] == "template"
    assert register["lambda"] == "return id(heatwhisper_bridge).last_write_addr();"
    assert register["update_interval"] == "never"
    for entity in (status, register):
        assert entity["entity_category"] == "diagnostic"


def test_wire_debug_guard_skips_logging_at_info():
    log_h = r"""
#pragma once
#include <cstdint>
#include <string>
#include <vector>
#define ESPHOME_LOG_LEVEL_NONE 0
#define ESPHOME_LOG_LEVEL_ERROR 1
#define ESPHOME_LOG_LEVEL_WARN 2
#define ESPHOME_LOG_LEVEL_INFO 3
#define ESPHOME_LOG_LEVEL_DEBUG 5
#define ESPHOME_LOG_HAS_DEBUG
namespace esphome {
inline std::vector<std::string> stub_wire_debug_logs;
template <typename... Args>
inline void stub_log(Args &&...args) { ((void) args, ...); }
inline void stub_record_debug(const char *tag, const char *fmt, const char *arg) {
  (void) fmt;
  if (std::string(tag) == "wire") stub_wire_debug_logs.emplace_back(arg);
}
template <typename... Args>
inline void stub_record_debug(const char *, Args &&...args) { ((void) args, ...); }
}  // namespace esphome
#define ESP_LOGI(tag, ...) ::esphome::stub_log(__VA_ARGS__)
#define ESP_LOGW(tag, ...) ::esphome::stub_log(__VA_ARGS__)
#define ESP_LOGD(tag, ...) ::esphome::stub_record_debug(tag, __VA_ARGS__)
#define ESP_LOGE(tag, ...) ::esphome::stub_log(__VA_ARGS__)
#define ESP_LOGV(tag, ...) ::esphome::stub_log(__VA_ARGS__)
"""
    logger_h = r"""
#pragma once
#include <cstdint>
namespace esphome {
namespace logger {
class Logger {
 public:
  uint8_t level{3};
  uint8_t get_log_level(const char *) const { return level; }
};
inline Logger stub_logger_instance;
inline Logger *global_logger = &stub_logger_instance;
}  // namespace logger
}  // namespace esphome
"""
    harness = r"""
#define USE_LOGGER
#include "heatwhisper.cpp"
#include <cassert>
#include <cstdio>

using namespace esphome;
using namespace esphome::heatwhisper;

struct TestHW : HeatWhisperComponent {
  using HeatWhisperComponent::tx_;
};

int main() {
  TestHW hw;
  uint8_t ack = 0x06;
  logger::global_logger->level = ESPHOME_LOG_LEVEL_INFO;
  stub_wire_debug_logs.clear();
  hw.tx_(&ack, 1);
  assert(stub_wire_debug_logs.empty());

  logger::global_logger->level = ESPHOME_LOG_LEVEL_DEBUG;
  hw.tx_(&ack, 1);
  assert(stub_wire_debug_logs.size() == 1);
  printf("wire debug guard ok\n");
  return 0;
}
"""
    stubs = dict(BASE_STUBS)
    stubs["esphome/core/log.h"] = log_h
    stubs["esphome/components/logger/logger.h"] = logger_h
    stubs["esphome/core/helpers.h"] = HELPERS_STUB
    stubs["esphome/components/number/number.h"] = NUMBER_STUB
    stubs["esphome/components/select/select.h"] = SELECT_STUB
    stubs["esphome/components/switch/switch.h"] = SWITCH_STUB
    stubs["esphome/components/uart/uart.h"] = UART_STUB
    _compile_and_run(harness, stubs, "wire_debug_guard")
