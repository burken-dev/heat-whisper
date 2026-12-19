# tests/test_bus_health.py — host tests for rollover-safe bus freshness,
# protocol timeouts, stale telemetry publication, and HA diagnostics.
import os
import re
import subprocess
import tempfile

import yaml

from tests.test_runtime_catalog import STUBS as BASE_STUBS

REPO = os.path.join(os.path.dirname(__file__), "..")
COMP = os.path.join(REPO, "components", "heatwhisper")
BUS_HEALTH_H = os.path.join(COMP, "bus_health.h")

HEALTH_HARNESS = r"""
#include "bus_health.h"
#include <cassert>
#include <cstdint>
#include <cstdio>
using namespace esphome::heatwhisper;

int main() {
  BusHealth health;
  assert(!health.healthy(0, 120000));
  assert(!health.seen());
  assert(!health.healthy(500, 120000));

  health.record_success(1000);
  assert(health.seen());
  assert(health.healthy(1000, 30000));
  assert(health.age_ms(1000) == 0);
  assert(health.healthy(30999, 30000));
  assert(health.age_ms(30999) == 29999);
  assert(!health.healthy(31000, 30000));
  assert(!health.healthy(31001, 30000));

  health.record_success(2000);
  assert(health.age_ms(2500) == 500);
  assert(health.healthy(121999, 120000));
  assert(!health.healthy(122000, 120000));
  assert(!health.healthy(122001, 120000));
  assert(!health.healthy(2500, 0));

  health.record_success(UINT32_MAX - 10);
  assert(health.age_ms(9) == 20);
  assert(health.healthy(9, 21));
  assert(!health.healthy(30, 21));
  assert(health.age_ms(30) == 41);

  health.record_success(9);
  assert(health.age_ms(9) == 0);
  assert(health.healthy(9, 120000));
  printf("bus health harness ok\n");
  return 0;
}
"""

SENSOR_STUB = r"""
#pragma once
#include <cmath>
#include <cstdint>
#include <vector>
#include "esphome/core/hal.h"
namespace esphome {
namespace sensor {
enum StateClass : uint8_t { STATE_CLASS_NONE = 0, STATE_CLASS_MEASUREMENT = 1, STATE_CLASS_TOTAL_INCREASING = 2 };
class Sensor;
class Filter {
  public:
    virtual ~Filter() = default;
    virtual bool apply(float &value) = 0;
};
class DeltaFilter : public Filter {
  public:
    DeltaFilter(float min_delta, float, float, float) : min_delta_(min_delta) {}
    bool apply(float &value) override {
      bool no_val = std::isnan(value);
      bool no_ref = std::isnan(last_value_);
      if (no_val && no_ref) return false;
      if (no_val || no_ref) { last_value_ = value; return true; }
      if (std::fabs(value - last_value_) > min_delta_) { last_value_ = value; return true; }
      return false;
    }
  private:
    float min_delta_;
    float last_value_{NAN};
};
class ThrottleFilter : public Filter {
  public:
    explicit ThrottleFilter(uint32_t min_ms) : min_ms_(min_ms) {}
    bool apply(float &value) override {
      uint32_t now = millis();
      if (last_input_ == 0 || now - last_input_ >= min_ms_) {
        last_input_ = now;
        return true;
      }
      (void) value;
      return false;
    }
  private:
    uint32_t min_ms_;
    uint32_t last_input_{0};
};
class ThrottleWithPriorityNanFilter : public Filter {
  public:
    explicit ThrottleWithPriorityNanFilter(uint32_t min_ms) : min_ms_(min_ms) {}
    bool apply(float &value) override {
      uint32_t now = millis();
      if (last_input_ == 0 || now - last_input_ >= min_ms_ || std::isnan(value)) {
        last_input_ = now;
        return true;
      }
      return false;
    }
  private:
    uint32_t min_ms_;
    uint32_t last_input_{0};
};
class HeartbeatFilter : public Filter {
  public:
    explicit HeartbeatFilter(uint32_t) {}
    bool apply(float &) override { return true; }
};
class Sensor {
  public:
    virtual ~Sensor() = default;
    float state{NAN};
    float raw_state{NAN};
    void publish_state(float value) {
      raw_state = value;
      for (auto *f : filters_) {
        if (!f->apply(value)) return;
      }
      state = value;
    }
    void internal_send_state_to_frontend(float value) { state = value; }
    void set_accuracy_decimals(uint8_t) {}
    void set_state_class(StateClass) {}
    void set_filters(std::vector<Filter *> filters) { filters_ = filters; }
    size_t filter_count() const { return filters_.size(); }
  private:
    std::vector<Filter *> filters_;
};
}  // namespace sensor
}  // namespace esphome
"""

FILTER_STUB = r"""
#pragma once
#include "esphome/components/sensor/sensor.h"
"""

LOG_STUB = r"""
#pragma once
#include <cstdint>
namespace esphome {
inline uint32_t stub_warning_count = 0;
template <typename... Args>
inline void stub_warn(Args &&...args) {
  stub_warning_count++;
  ((void) args, ...);
}
template <typename... Args>
inline void stub_log(Args &&...args) { ((void) args, ...); }
}  // namespace esphome
#define ESP_LOGI(tag, ...) ::esphome::stub_log(__VA_ARGS__)
#define ESP_LOGW(tag, ...) ::esphome::stub_warn(__VA_ARGS__)
#define ESP_LOGD(tag, ...) ::esphome::stub_log(__VA_ARGS__)
#define ESP_LOGE(tag, ...) ::esphome::stub_log(__VA_ARGS__)
#define ESP_LOGV(tag, ...) ::esphome::stub_log(__VA_ARGS__)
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
#include <cmath>
#include <cstdint>
#include <cstdio>
#include <cstring>
#include <vector>

using namespace esphome;
using namespace esphome::heatwhisper;

struct TestHW : HeatWhisperComponent {
  using HeatWhisperComponent::grant_;
  using HeatWhisperComponent::grant_present_;
  using HeatWhisperComponent::on_frame_;
  using HeatWhisperComponent::on_modbus_frame_;
  using HeatWhisperComponent::pending_;
  using HeatWhisperComponent::pending_cnt_;
  using HeatWhisperComponent::pending_fc_;
  using HeatWhisperComponent::poll_one_;
  using HeatWhisperComponent::sensors_;
  using HeatWhisperComponent::writes_;
};

static void reset_all() {
  stub_millis = 0;
  stub_warning_count = 0;
  stub_tx_bytes.clear();
  App.sensors.clear();
  App.numbers.clear();
  App.switches.clear();
  App.selects.clear();
  App.buttons.clear();
}

static std::vector<uint8_t> announcement(const char *model) {
  std::vector<uint8_t> f = {0x5C, 0x00, 0x20, 0x6D, 0x00, 0x00, 0x00, 0x00};
  for (const char *p = model; *p; p++) f.push_back((uint8_t) *p);
  f[4] = (uint8_t) (f.size() - 5);
  f.push_back(nibe::calc_crc_5c(f.data()));
  return f;
}

static void hear_model(TestHW &hw, const char *model) {
  auto f = announcement(model);
  hw.on_frame_(f.data(), (uint8_t) f.size());
}

static std::vector<uint8_t> data_frame(uint16_t addr, uint16_t raw) {
  std::vector<uint8_t> f = {0x5C, 0x00, 0x20, 0x68, 0x04,
                            (uint8_t) addr, (uint8_t) (addr >> 8),
                            (uint8_t) raw, (uint8_t) (raw >> 8)};
  f.push_back(nibe::calc_crc_5c(f.data()));
  return f;
}

static void hear_data(TestHW &hw) {
  auto f = data_frame(40004, 125);
  hw.on_frame_(f.data(), (uint8_t) f.size());
}

static sensor::Sensor *sensor_for(TestHW &hw, uint16_t addr) {
  for (auto *sensor : hw.sensors_)
    if (sensor->get_register() == addr) return sensor;
  return nullptr;
}

static void append_crc(std::vector<uint8_t> &frame) {
  uint16_t crc = HeatWhisperComponent::crc16_modbus(frame.data(), frame.size() - 2);
  frame[frame.size() - 2] = crc & 0xFF;
  frame[frame.size() - 1] = crc >> 8;
}

static void enable_control(TestHW &hw, uint8_t protocol) {
  hw.set_api_provisioned_for_test(true);
  hw.set_protocol_is_modbus(protocol == 1);
  hw.set_model("F750");
  hw.setup();
  ControlGrant grant{};
  grant.version = kControlGrantVersion;
  grant.protocol = protocol;
  std::strncpy(grant.confirmed_model, "F750", sizeof(grant.confirmed_model) - 1);
  hw.grant_ = grant;
  hw.grant_present_ = true;
  assert(hw.security_mode() == SecurityMode::CONTROL);
}

int main() {
  // NIBE: exact 120s boundary, immediate unknown publication, one log per
  // fresh-to-stale transition, and recovery with identical value inside throttle window.
  {
    reset_all();
    TestHW hw;
    hw.set_model("F750");
    hw.setup();
    assert(!hw.bus_seen());
    assert(!hw.bus_healthy());
    assert(!hw.sensors_.empty());
    for (auto *sensor : hw.sensors_) {
      const auto *m = hw.meta_for(sensor->get_register());
      assert(sensor->filter_count() == ((m && m->factor > 1) ? 2u : 1u));
    }
    hw.loop();
    assert(stub_warning_count == 0);  // cold bus is not a fresh-to-stale transition

    stub_millis = 1000;
    hear_data(hw);
    assert(hw.bus_seen());
    assert(hw.bus_healthy());
    assert(hw.bus_age_ms() == 0);
    auto *outdoor = sensor_for(hw, 40004);
    assert(outdoor != nullptr);
    hw.on_value(40004, 12.5f);
    assert(outdoor->state == 12.5f);

    stub_millis = 120999;
    hw.loop();
    assert(hw.bus_healthy());
    assert(hw.bus_age_ms() == 119999);
    assert(outdoor->state == 12.5f);

    stub_warning_count = 0;
    stub_millis = 121000;
    hw.loop();
    assert(!hw.bus_healthy());
    assert(hw.bus_age_ms() == 120000);
    assert(std::isnan(outdoor->state));
    assert(stub_warning_count == 1);
    hw.loop();
    assert(stub_warning_count == 1);

    // Recovery within 60s throttle window with the exact same value (12.5f)
    // must restore state instead of being dropped by DeltaFilter or ThrottleFilter.
    stub_millis = 130001;
    hear_data(hw);
    hw.on_value(40004, 12.5f);
    assert(hw.bus_healthy());
    assert(hw.bus_age_ms() == 0);
    assert(outdoor->state == 12.5f);

    stub_warning_count = 0;
    stub_millis = 250001;
    hw.loop();
    assert(!hw.bus_healthy());
    assert(std::isnan(outdoor->state));
    assert(stub_warning_count == 1);
  }

  // NIBE poll slots and model announcements are not pump data. Only a frame
  // carrying at least one valid active-model value refreshes freshness.
  {
    reset_all();
    TestHW hw;
    hw.set_model("F750");
    hw.setup();
    stub_millis = 1000;
    hear_model(hw, "F750");
    assert(!hw.bus_healthy());

    for (uint8_t cmd : {0x69, 0x6B}) {
      std::vector<uint8_t> poll = {0x5C, 0x00, 0x20, cmd, 0x00, 0x00};
      poll.back() = nibe::calc_crc_5c(poll.data());
      hw.on_frame_(poll.data(), (uint8_t) poll.size());
      assert(hw.modbus40_seen());
      assert(!hw.bus_healthy());
    }

    hear_data(hw);
    assert(hw.bus_healthy());
    assert(hw.bus_age_ms() == 0);

    stub_millis = 2000;
    auto unknown = data_frame(49999, 1);
    hw.on_frame_(unknown.data(), (uint8_t) unknown.size());
    assert(hw.bus_age_ms() == 1000);
  }

  // Modbus: a CRC-valid response refreshes health; a corrupt one does not;
  // the exact 30s boundary invalidates telemetry.
  {
    reset_all();
    TestHW hw;
    hw.set_protocol_is_modbus(true);
    hw.set_model("F750");
    hw.setup();
    stub_millis = 1000;
    hw.poll_one_();
    std::vector<uint8_t> response = {1, 3, 2, 0, 0, 0, 0};
    append_crc(response);
    hw.on_modbus_frame_(response.data(), response.size());
    assert(hw.bus_healthy());
    assert(hw.bus_age_ms() == 0);
    auto *outdoor = sensor_for(hw, 40004);
    assert(outdoor != nullptr && outdoor->state == 0.0f);

    // Modbus stale inside 60s throttle window must still publish NAN and recover
    // with the exact same value (0.0f) when communication resumes.
    stub_millis = 10000;
    hw.poll_one_();
    append_crc(response);
    hw.on_modbus_frame_(response.data(), response.size());
    assert(hw.bus_healthy());
    assert(outdoor->state == 0.0f);
    stub_millis = 40000;
    hw.loop();
    assert(!hw.bus_healthy());
    assert(std::isnan(outdoor->state));
    stub_millis = 45000;
    hw.poll_one_();
    hw.on_modbus_frame_(response.data(), response.size());
    hw.on_value(40004, 0.0f);
    assert(hw.bus_healthy());
    assert(outdoor->state == 0.0f);

    hw.poll_one_();
    stub_millis = 74999;
    assert(hw.bus_healthy());
    assert(hw.bus_age_ms() == 29999);

    std::vector<uint8_t> corrupt(5 + 2 * hw.pending_cnt_);
    corrupt[0] = 1;
    corrupt[1] = hw.pending_fc_;
    corrupt[2] = 2 * hw.pending_cnt_;
    append_crc(corrupt);
    corrupt[corrupt.size() - 2] ^= 1;
    hw.on_modbus_frame_(corrupt.data(), corrupt.size());
    stub_millis = 75000;
    assert(!hw.bus_healthy());
    assert(hw.bus_age_ms() == 30000);

    stub_warning_count = 0;
    hw.loop();
    assert(std::isnan(outdoor->state));
    assert(stub_warning_count == 1);
    hw.loop();
    assert(stub_warning_count == 1);
  }

  // CRC-valid but semantically invalid read values and write ACKs do not
  // refresh freshness or complete a queued write.
  {
    reset_all();
    TestHW hw;
    enable_control(hw, 1);
    stub_millis = 1000;
    hw.poll_one_();
    std::vector<uint8_t> invalid_read = {1, 3, 2, 0x13, 0x89, 0, 0};  // 5001 > 40004 max 500
    append_crc(invalid_read);
    hw.on_modbus_frame_(invalid_read.data(), invalid_read.size());
    assert(!hw.bus_healthy());
    assert(std::isnan(sensor_for(hw, 40004)->state));

    hw.poll_one_();
    std::vector<uint8_t> valid_read = {1, 3, 2, 0, 0, 0, 0};
    append_crc(valid_read);
    hw.on_modbus_frame_(valid_read.data(), valid_read.size());
    assert(hw.bus_healthy());

    stub_millis = 20000;
    hw.queue_write(47011, 5);
    assert(hw.writes_.size() == 1);
    hw.poll_one_();
    std::vector<uint8_t> invalid_ack(stub_tx_bytes.begin(), stub_tx_bytes.begin() + 6);
    invalid_ack.resize(8);
    invalid_ack[5] = 2;  // FC16 ACK quantity must echo the requested one register
    append_crc(invalid_ack);
    hw.on_modbus_frame_(invalid_ack.data(), invalid_ack.size());
    assert(hw.writes_.size() == 1);
    assert(hw.bus_age_ms() == 19000);

    stub_millis = 31000;
    assert(!hw.bus_healthy());
  }

  // A queued Modbus write must be reauthorized at transmit time. At the
  // exact stale boundary poll_one_ must send no frame and drop the write.
  {
    reset_all();
    TestHW hw;
    enable_control(hw, 1);
    stub_millis = 1000;
    hw.poll_one_();
    std::vector<uint8_t> response = {1, 3, 2, 0, 0, 0, 0};
    append_crc(response);
    hw.on_modbus_frame_(response.data(), response.size());
    assert(hw.bus_healthy());
    hw.queue_write(47011, 5);
    assert(hw.writes_.size() == 1);

    stub_millis = 31000;
    assert(!hw.bus_healthy());
    stub_tx_bytes.clear();
    hw.poll_one_();
    assert(stub_tx_bytes.empty());
    assert(hw.writes_.empty());
    assert(!hw.pending_);
  }

  // The NIBE MODBUS40 write slot applies the same transmit-time policy.
  {
    reset_all();
    TestHW hw;
    enable_control(hw, 0);
    stub_millis = 1000;
    hear_data(hw);
    hw.queue_write(47011, 5);
    assert(hw.writes_.size() == 1);
    hw.grant_.pending_reboot = 1;  // authorization changed after enqueue
    assert(hw.security_mode() == SecurityMode::CLAIMED);

    std::vector<uint8_t> slot = {0x5C, 0x00, 0x20, 0x6B, 0x00, 0x00};
    slot.back() = nibe::calc_crc_5c(slot.data());
    stub_tx_bytes.clear();
    hw.on_frame_(slot.data(), (uint8_t) slot.size());
    assert(stub_tx_bytes.size() == 1 && stub_tx_bytes[0] == 0x06);
    assert(hw.writes_.empty());
  }

  // Discrete sensors (factor <= 1) are unthrottled so 45001 Alarm 0 -> 251 within 60s
  // is never swallowed; analog sensors throttle before delta and pass 0.1C & 0.01kW steps;
  // unconnected BT50 sentinel (0x8000) publishes NAN without breaking bus_healthy().
  {
    reset_all();
    TestHW hw;
    hw.set_model("F750");
    hw.setup();

    auto *alarm = sensor_for(hw, 45001);
    auto *outdoor = sensor_for(hw, 40004);
    auto *add_pwr = sensor_for(hw, 43084);
    auto *room = sensor_for(hw, 40033);
    assert(alarm && outdoor && add_pwr && room);

    stub_millis = 5000;
    hw.on_value(45001, 0.0f);
    assert(alarm->state == 0.0f);
    stub_millis = 10000;
    hw.on_value(45001, 251.0f);
    assert(alarm->state == 251.0f);  // immediate, not swallowed

    stub_millis = 5000;
    hw.on_value(40004, 20.0f);
    assert(outdoor->state == 20.0f);
    stub_millis = 15000;
    hw.on_value(40004, 25.0f);  // throttled: must NOT poison DeltaFilter::last_value_
    assert(outdoor->state == 20.0f);
    stub_millis = 66000;
    hw.on_value(40004, 25.0f);
    assert(outdoor->state == 25.0f);  // publishes once 60s throttle opens
    stub_millis = 130000;
    hw.on_value(40004, 25.1f);
    assert(outdoor->state > 25.05f && outdoor->state < 25.15f);

    // 20.0f -> 20.1f has float32 diff 0.0999985f < 0.1f; must pass 0.04f delta
    stub_millis = 200000;
    hw.on_value(40004, 20.0f);
    assert(outdoor->state == 20.0f);
    stub_millis = 270000;
    hw.on_value(40004, 20.1f);
    assert(outdoor->state > 20.05f && outdoor->state < 20.15f);

    // 43084 factor=100: 0.00 -> 0.05 kW must pass
    stub_millis = 5000;
    hw.on_value(43084, 0.0f);
    assert(add_pwr->state == 0.0f);
    stub_millis = 70000;
    hw.on_value(43084, 0.05f);
    assert(add_pwr->state > 0.049f && add_pwr->state < 0.051f);

    // 40033 unconnected sensor sentinel 0x8000 -> NAN while bus stays healthy
    stub_millis = 80000;
    hw.on_value(40033, 21.5f);
    assert(room->state == 21.5f);
    stub_millis = 85000;
    auto f_bt50 = data_frame(40033, 0x8000);
    hw.on_frame_(f_bt50.data(), (uint8_t) f_bt50.size());
    assert(hw.bus_healthy());
    assert(hw.bus_age_ms() == 0);
    assert(std::isnan(room->state));
  }

  printf("bus component harness ok\n");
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
            ["g++", "-std=c++17", "-Wall", "-Werror", "-DUSE_NETWORK", src,
             "-o", exe, f"-I{td}", f"-I{COMP}"],
            capture_output=True, text=True,
        )
        assert proc.returncode == 0, f"compile failed:\n{proc.stderr}"
        proc = subprocess.run([exe], capture_output=True, text=True)
        assert proc.returncode == 0, f"harness failed:\n{proc.stdout}\n{proc.stderr}"


def test_bus_health_freshness_rollover_and_timeouts():
    assert os.path.exists(BUS_HEALTH_H), "components/heatwhisper/bus_health.h missing"
    _compile_and_run(HEALTH_HARNESS, {}, "bus_health")


def test_component_reports_age_and_invalidates_stale_sensors_once():
    stubs = dict(BASE_STUBS)
    stubs["esphome/components/sensor/sensor.h"] = SENSOR_STUB
    stubs["esphome/components/sensor/filter.h"] = FILTER_STUB
    stubs["esphome/core/log.h"] = LOG_STUB
    stubs["esphome/components/uart/uart.h"] = UART_STUB
    _compile_and_run(COMPONENT_HARNESS, stubs, "bus_component")


def test_ha_bus_diagnostics_are_read_only_and_thirty_second():
    with open(os.path.join(REPO, "packages", "base.yaml")) as fh:
        config = yaml.safe_load(fh)
    healthy = next(item for item in config["binary_sensor"]
                   if item.get("id") == "heatwhisper_bus_healthy")
    age = next(item for item in config["sensor"]
               if item.get("id") == "heatwhisper_bus_age_seconds")
    assert healthy["platform"] == "template"
    assert healthy["name"] == "HeatWhisper Bus Healthy"
    assert "lambda" not in healthy  # interval automation publishes this entity
    assert age["platform"] == "template"
    assert age["name"] == "HeatWhisper Bus Age Seconds"
    assert age["lambda"] == (
        "return id(heatwhisper_bridge).bus_seen() "
        "? (id(heatwhisper_bridge).bus_age_ms() / 1000.0f) : NAN;"
    )
    assert age["unit_of_measurement"] == "s"
    assert age["update_interval"] == "30s"
    publication = next(item for item in config["interval"]
                       if "heatwhisper_bus_healthy" in item["then"][0].get("lambda", ""))
    assert publication["interval"] == "30s"
    assert publication["then"][0]["lambda"].strip() == (
        "id(heatwhisper_bus_healthy).publish_state(id(heatwhisper_bridge).bus_healthy());")
    for entity in (healthy, age):
        assert entity["entity_category"] == "diagnostic"
    for name, expected in ((healthy["name"], "heatwhisper_bus_healthy"),
                           (age["name"], "heatwhisper_bus_age_seconds")):
        assert re.sub(r"[^a-z0-9]+", "_", name.lower()).strip("_") == expected
