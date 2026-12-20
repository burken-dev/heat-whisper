# tests/test_ota_alarm_reset.py — OTA-scoped one-shot alarm-251 reset.
# After a firmware update the pump may latch 251 (Modbus comm loss) while
# HeatWhisper was offline. Only that self-caused outage may auto-reset, and
# only when the live alarm reads exactly 251. Anything else stays manual.
import os
import subprocess
import tempfile

from tests.test_runtime_catalog import COMPONENT_CPP_PATHS, STUBS as BASE_STUBS

REPO = os.path.join(os.path.dirname(__file__), "..")
COMP = os.path.join(REPO, "components", "heatwhisper")
HDR = os.path.join(COMP, "heatwhisper.h")
CPP = os.path.join(COMP, "heatwhisper.cpp")

PREFS_STUB = r"""
#pragma once
#include <cstdint>
#include <cstring>
#include <map>
#include <vector>
namespace esphome {
inline std::map<uint32_t, std::vector<uint8_t>> &stub_pref_store() {
  static std::map<uint32_t, std::vector<uint8_t>> store;
  return store;
}
class ESPPreferenceObject {
 public:
  uint32_t type_{0};
  template <typename T> bool load(T *out) {
    auto it = stub_pref_store().find(type_);
    if (it == stub_pref_store().end() || it->second.size() != sizeof(T)) return false;
    std::memcpy(out, it->second.data(), sizeof(T));
    return true;
  }
  template <typename T> bool save(const T *in) {
    auto &bytes = stub_pref_store()[type_];
    const auto *data = reinterpret_cast<const uint8_t *>(in);
    bytes.assign(data, data + sizeof(T));
    return true;
  }
};
class ESPPreferences {
 public:
  int sync_count{0};
  template <typename T> ESPPreferenceObject make_preference(uint32_t type, bool) {
    ESPPreferenceObject pref;
    pref.type_ = type;
    return pref;
  }
  bool sync() { sync_count++; return true; }
};
inline ESPPreferences stub_preferences;
inline ESPPreferences *global_preferences = &stub_preferences;
}  // namespace esphome
"""

OTA_BACKEND_STUB = r"""
#pragma once
#include <cstdint>
#include <vector>
namespace esphome::ota {
enum OTAState { OTA_COMPLETED = 0, OTA_STARTED, OTA_IN_PROGRESS, OTA_ABORT, OTA_ERROR };
class OTAComponent {};
class OTAGlobalStateListener {
 public:
  virtual ~OTAGlobalStateListener() = default;
  virtual void on_ota_global_state(OTAState state, float progress, uint8_t error, OTAComponent *component) = 0;
};
class OTAGlobalCallback {
 public:
  void add_global_state_listener(OTAGlobalStateListener *l) { listeners_.push_back(l); }
  void notify_ota_state(OTAState state, float progress, uint8_t error, OTAComponent *c) {
    for (auto *l : listeners_) l->on_ota_global_state(state, progress, error, c);
  }
  void clear() { listeners_.clear(); }
 private:
  std::vector<OTAGlobalStateListener *> listeners_;
};
inline OTAGlobalCallback *get_global_ota_callback() {
  static OTAGlobalCallback cb;
  return &cb;
}
}  // namespace esphome::ota
"""

STUBS = dict(BASE_STUBS)
STUBS["esphome/core/preferences.h"] = PREFS_STUB
STUBS["esphome/components/ota/ota_backend.h"] = OTA_BACKEND_STUB

HARNESS = r"""
#include "heatwhisper.h"
#include "picker.h"
#include <algorithm>
#include <cassert>
#include <cstdio>
#include <cstring>

using namespace esphome;
using namespace esphome::heatwhisper;

struct TestHW : HeatWhisperComponent {
  using HeatWhisperComponent::on_frame_;
  using HeatWhisperComponent::polled_;
  using HeatWhisperComponent::writes_;
};

static void reset_all() {
  stub_pref_store().clear();
  stub_preferences.sync_count = 0;
  stub_millis = 0;
  ota::get_global_ota_callback()->clear();
  App.sensors.clear(); App.numbers.clear(); App.switches.clear(); App.selects.clear(); App.buttons.clear();
  App.reboot_count = 0;
}

// Prefs survive a reboot; RAM/App/millis do not.
static void soft_reboot_reset() {
  stub_millis = 0;
  ota::get_global_ota_callback()->clear();
  App.sensors.clear(); App.numbers.clear(); App.switches.clear(); App.selects.clear(); App.buttons.clear();
  App.reboot_count = 0;
}

static ControlGrant valid_grant(const char *model = "F750", uint8_t protocol = 0,
                                uint8_t pending = 0) {
  ControlGrant g{};
  g.version = kControlGrantVersion;
  g.protocol = protocol;
  std::strncpy(g.confirmed_model, model, sizeof(g.confirmed_model) - 1);
  g.pending_reboot = pending;
  return g;
}

static void store_grant(const ControlGrant &g) {
  auto pref = global_preferences->make_preference<ControlGrant>(HW_GRANT_TYPE, true);
  pref.save(&g);
}

// 0x68 data frame carrying a single s16 register (e.g. 45001 alarm).
static void hear_alarm(TestHW &hw, int32_t raw) {
  uint16_t addr = 45001;
  std::vector<uint8_t> f = {0x5C, 0x00, 0x20, 0x68, 0x04,
                            (uint8_t)(addr & 0xFF), (uint8_t)(addr >> 8),
                            (uint8_t)(raw & 0xFF), (uint8_t)((raw >> 8) & 0xFF)};
  f.push_back(nibe::calc_crc_5c(f.data()));
  hw.on_frame_(f.data(), (uint8_t) f.size());
}

int main() {
  // A. OTA reboot + live alarm 251 -> exactly one automatic reset.
  {
    reset_all();
    store_grant(valid_grant());
    TestHW hw;
    hw.set_api_provisioned_for_test(true);
    hw.set_model("F750");
    hw.setup();
    assert(hw.security_mode() == SecurityMode::CONTROL);
    hw.schedule_ota_reboot();

    soft_reboot_reset();
    TestHW rebooted;
    rebooted.set_api_provisioned_for_test(true);
    rebooted.set_model("F750");
    rebooted.setup();
    assert(rebooted.security_mode() == SecurityMode::CONTROL);
    assert(rebooted.writes_.empty());
    hear_alarm(rebooted, 251);
    assert(rebooted.writes_.size() == 1);
    assert(rebooted.writes_.front().addr == 45171 && rebooted.writes_.front().raw == 1);
    rebooted.writes_.pop_sent();
    hear_alarm(rebooted, 251);
    assert(rebooted.writes_.empty());  // one-shot: no repeat
  }

  // B. OTA reboot + live alarm 184 (real fault) -> never reset, flag consumed.
  {
    reset_all();
    store_grant(valid_grant());
    TestHW hw;
    hw.set_api_provisioned_for_test(true);
    hw.set_model("F750");
    hw.setup();
    hw.schedule_ota_reboot();

    soft_reboot_reset();
    TestHW rebooted;
    rebooted.set_api_provisioned_for_test(true);
    rebooted.set_model("F750");
    rebooted.setup();
    hear_alarm(rebooted, 184);
    assert(rebooted.writes_.empty());
    hear_alarm(rebooted, 251);
    assert(rebooted.writes_.empty());  // flag was consumed by the 184 reading
  }

  // C. No OTA reboot + live alarm 251 -> no automatic reset (manual only).
  {
    reset_all();
    store_grant(valid_grant());
    TestHW hw;
    hw.set_api_provisioned_for_test(true);
    hw.set_model("F750");
    hw.setup();
    assert(hw.security_mode() == SecurityMode::CONTROL);
    hear_alarm(hw, 251);
    assert(hw.writes_.empty());
  }

  // D. OTA reboot without CONTROL -> no automatic reset (fail closed).
  {
    reset_all();
    TestHW hw;
    hw.set_api_provisioned_for_test(true);
    hw.set_model("F750");
    hw.setup();
    assert(hw.security_mode() == SecurityMode::CLAIMED);
    hw.schedule_ota_reboot();

    soft_reboot_reset();
    TestHW rebooted;
    rebooted.set_api_provisioned_for_test(true);
    rebooted.set_model("F750");
    rebooted.setup();
    hear_alarm(rebooted, 251);
    assert(rebooted.writes_.empty());
  }

  // E. OTAGlobalStateListener (OTA_COMPLETED from pull/native OTA) arms NVS flag +
  //    45001 is always polled even when excluded from custom selection.
  {
    reset_all();
    store_grant(valid_grant());
    HeatWhisperSelection custom{};
    custom.version = 2;
    custom.count = 1;
    custom.addrs[0] = 40004;
    global_preferences->make_preference<HeatWhisperSelection>(HW_SEL_V2_TYPE, true).save(&custom);

    TestHW hw;
    hw.set_api_provisioned_for_test(true);
    hw.set_model("F750");
    hw.setup();
    int before_sync = stub_preferences.sync_count;
    ota::get_global_ota_callback()->notify_ota_state(ota::OTA_COMPLETED, 100.0f, 0, nullptr);
    assert(stub_preferences.sync_count > before_sync);

    soft_reboot_reset();
    TestHW rebooted;
    rebooted.set_api_provisioned_for_test(true);
    rebooted.set_model("F750");
    rebooted.setup();
    assert(std::find(rebooted.polled_.begin(), rebooted.polled_.end(), 45001) != rebooted.polled_.end());
    hear_alarm(rebooted, 251);
    assert(rebooted.writes_.size() == 1);
    assert(rebooted.writes_.front().addr == 45171 && rebooted.writes_.front().raw == 1);
    rebooted.writes_.pop_sent();
    hear_alarm(rebooted, 251);
    assert(rebooted.writes_.empty());
  }

  printf("ota alarm reset harness ok\n");
  return 0;
}
"""


def _compile_and_run():
    with tempfile.TemporaryDirectory() as td:
        for rel, content in STUBS.items():
            path = os.path.join(td, rel)
            os.makedirs(os.path.dirname(path), exist_ok=True)
            with open(path, "w") as fh:
                fh.write(content)
        src = os.path.join(td, "harness.cpp")
        exe = os.path.join(td, "harness")
        with open(src, "w") as fh:
            fh.write(HARNESS)
        proc = subprocess.run(
            ["g++", "-std=c++17", "-Wall", "-Werror", "-DUSE_NETWORK", "-DUSE_OTA_STATE_LISTENER",
             src, *COMPONENT_CPP_PATHS, "-o", exe, f"-I{td}", f"-I{COMP}"],
            capture_output=True, text=True)
        assert proc.returncode == 0, f"compile failed:\n{proc.stderr}"
        proc = subprocess.run([exe], capture_output=True, text=True)
        assert proc.returncode == 0, f"harness failed:\n{proc.stdout}\n{proc.stderr}"
        assert "ota alarm reset harness ok" in proc.stdout


def test_ota_alarm_reset_harness():
    _compile_and_run()
