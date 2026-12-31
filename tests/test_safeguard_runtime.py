# tests/test_safeguard_runtime.py — Task 3: persist + validate safeguards and
# enforce external-write latch gates. Host-compiles the real component
# (heatwhisper.cpp + safeguard.cpp + nibe_bus.cpp + picker_handler.cpp) against
# ESPHome stubs with an in-memory preference store whose saves can be forced to
# fail, so persistence/reboot and authorization are executed, not just greppped.
import os
import subprocess
import tempfile

from tests.test_runtime_catalog import (
    COMPONENT_CPP_PATHS,
    STUBS as BASE_STUBS,
)

REPO = os.path.join(os.path.dirname(__file__), "..")
COMP = os.path.join(REPO, "components", "heatwhisper")

# In-memory preference store; stub_pref_save_fails lets one test force NVS
# write failure, mirroring a full flash/EEPROM at save time.
PREFS_STUB = r"""
#pragma once
#include <cstdint>
#include <cstring>
#include <functional>
#include <map>
#include <vector>
namespace esphome {
inline std::map<uint32_t, std::vector<uint8_t>> &stub_pref_store() {
  static std::map<uint32_t, std::vector<uint8_t>> store;
  return store;
}
inline bool stub_pref_save_fails = false;        // fail every save
inline uint32_t stub_pref_save_fail_type = 0;    // fail saves of this exact type
inline int stub_pref_save_fail_count = 0;        // fail this many subsequent saves
inline std::function<void()> stub_pref_save_hook; // one-shot interleaving hook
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
    if (stub_pref_save_fails) return false;
    if (stub_pref_save_fail_type != 0 && type_ == stub_pref_save_fail_type) return false;
    if (stub_pref_save_fail_count > 0) {
      stub_pref_save_fail_count--;
      return false;
    }
    if (stub_pref_save_hook) {
      auto hook = std::move(stub_pref_save_hook);
      stub_pref_save_hook = nullptr;
      hook();
    }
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
  bool sync() {
    sync_count++;
    return true;
  }
};
inline ESPPreferences stub_preferences;
inline ESPPreferences *global_preferences = &stub_preferences;
}  // namespace esphome
"""

STUBS = dict(BASE_STUBS)
STUBS["esphome/core/log.h"] = r"""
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
STUBS["esphome/core/preferences.h"] = PREFS_STUB
STUBS["esphome/components/number/number.h"] = r"""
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

# Shared helpers + TestHW, shared by every focused scenario harness.
PREAMBLE = r"""
#include "heatwhisper.h"
#include <cassert>
#include <cstdio>
#include <cstring>
#include <vector>

using namespace esphome;
using namespace esphome::heatwhisper;

struct TestHW : HeatWhisperComponent {
  using HeatWhisperComponent::activate_model_;
  using HeatWhisperComponent::on_frame_;
  using HeatWhisperComponent::record_bus_success_;
  using HeatWhisperComponent::writes_;
  using HeatWhisperComponent::safeguards_;
  using HeatWhisperComponent::safeguard_blocked_;
  using HeatWhisperComponent::saved_safeguards_;
  using HeatWhisperComponent::safeguard_persist_failed_;
  using HeatWhisperComponent::grant_;
  using HeatWhisperComponent::grant_present_;
  using HeatWhisperComponent::model_reboot_required_;
  using HeatWhisperComponent::persist_safeguard_latch_;
  using HeatWhisperComponent::observe_safeguard_;
};

[[maybe_unused]] static void reset_app() {
  App.sensors.clear(); App.numbers.clear(); App.switches.clear(); App.selects.clear(); App.buttons.clear();
  App.text_sensors.clear(); App.text_sensor_entities.clear(); App.text_sensor_fields.clear();
  App.button_titles.clear(); App.button_fields.clear();
  App.text_sensor_hashes.clear(); App.button_hashes.clear();
  App.reboot_count = 0;
}

[[maybe_unused]] static void reset_all() {
  stub_pref_store().clear();
  stub_warning_count = 0;
  stub_pref_save_fails = false;
  stub_pref_save_fail_type = 0;
  stub_pref_save_fail_count = 0;
  stub_pref_save_hook = nullptr;
  stub_millis = 0;
  reset_app();
}

[[maybe_unused]] static ControlGrant valid_grant(const char *model = "F750") {
  ControlGrant g{};
  g.version = kControlGrantVersion;
  g.protocol = 0;
  std::strncpy(g.confirmed_model, model, sizeof(g.confirmed_model) - 1);
  g.pending_reboot = 0;
  return g;
}

[[maybe_unused]] static void store_grant(const ControlGrant &g) {
  global_preferences->make_preference<ControlGrant>(HW_GRANT_TYPE, true).save(&g);
}

[[maybe_unused]] static HeatWhisperSelection make_selection(const std::vector<uint16_t> &addrs, uint64_t ro_mask = 0) {
  HeatWhisperSelection s{};
  s.version = 2;
  s.count = (uint16_t) addrs.size();
  for (size_t i = 0; i < addrs.size(); i++) s.addrs[i] = addrs[i];
  s.set_ro_mask(ro_mask);
  return s;
}

[[maybe_unused]] static void store_selection(const HeatWhisperSelection &s) {
  global_preferences->make_preference<HeatWhisperSelection>(HW_SEL_V2_TYPE, true).save(&s);
}

[[maybe_unused]] static void store_safeguards(const HeatWhisperSafeguards &s) {
  global_preferences->make_preference<HeatWhisperSafeguards>(HW_SAFEGUARD_TYPE, true).save(&s);
}

[[maybe_unused]] static HeatWhisperSafeguards load_safeguards_nvs() {
  HeatWhisperSafeguards s{};
  global_preferences->make_preference<HeatWhisperSafeguards>(HW_SAFEGUARD_TYPE, true).load(&s);
  return s;
}

// Boot a provisioned CONTROL component under `model` with a saved writable selection.
[[maybe_unused]] static void make_guardian(TestHW &hw, const char *model, const std::vector<uint16_t> &sel_addrs) {
  store_grant(valid_grant(model));
  store_selection(make_selection(sel_addrs));
  hw.set_api_provisioned_for_test(true);
  hw.set_model(model);
  hw.setup();
}

[[maybe_unused]] static const PickerSafeguardSnapshot *snap_find(const PickerSnapshot &snap, uint16_t addr) {
  for (uint16_t i = 0; i < snap.safeguard_count; i++)
    if (snap.safeguards[i].addr == addr) return &snap.safeguards[i];
  return nullptr;
}

[[maybe_unused]] static HeatWhisperSafeguards rec1(uint16_t addr, int32_t raw, uint32_t timeout_sec) {
  HeatWhisperSafeguards s{};
  s.version = 1;
  std::strncpy(s.model, "F750", sizeof(s.model) - 1);
  s.count = 1;
  s.entries[0].addr = addr;
  s.entries[0].fallback_raw = raw;
  s.entries[0].timeout_sec = timeout_sec;
  return s;
}

// Task 4 helpers: all state transitions enter through real readbacks/loop/TX.
[[maybe_unused]] static void boot_one(TestHW &hw, uint16_t addr = 47011, int32_t fallback = 0,
                                      uint32_t timeout_sec = 60, bool latched = false) {
  HeatWhisperSafeguards r = rec1(addr, fallback, timeout_sec);
  r.entries[0].latched = latched ? 1 : 0;
  store_safeguards(r);
  make_guardian(hw, "F750", {addr});
  hw.record_bus_success_();
}

[[maybe_unused]] static std::vector<uint8_t> write_slot() {
  std::vector<uint8_t> slot = {0x5C, 0x00, 0x20, 0x6B, 0x00, 0x00};
  slot.back() = nibe::calc_crc_5c(slot.data());
  return slot;
}

[[maybe_unused]] static void drive_write_slot(TestHW &hw) {
  std::vector<uint8_t> slot = write_slot();
  stub_tx_bytes.clear();
  hw.on_frame_(slot.data(), (uint8_t) slot.size());
}

[[maybe_unused]] static void assert_last_tx_write(uint16_t addr, int32_t raw) {
  uint8_t expected[10];
  nibe::encode_write(addr, raw, expected);
  assert(stub_tx_bytes == std::vector<uint8_t>(expected, expected + 10));
}

[[maybe_unused]] static void reject_last_write(TestHW &hw) {
  std::vector<uint8_t> response = {0x5C, 0x00, 0x20, 0x6C, 0x01, 0x00, 0x00};
  response.back() = nibe::calc_crc_5c(response.data());
  stub_tx_bytes.clear();
  hw.on_frame_(response.data(), (uint8_t) response.size());
  assert(stub_tx_bytes == std::vector<uint8_t>{0x06});
}

[[maybe_unused]] static text_sensor::TextSensor *find_text(const char *title) {
  for (size_t i = 0; i < App.text_sensors.size(); i++)
    if (App.text_sensors[i] == title) return App.text_sensor_entities[i];
  return nullptr;
}

[[maybe_unused]] static button::Button *find_button(const char *title) {
  for (size_t i = 0; i < App.button_titles.size(); i++)
    if (App.button_titles[i] == title) return App.buttons[i];
  return nullptr;
}
"""


def _compile_and_run(main_body, marker, overrides=None, extra_flags=()):
    stubs = dict(STUBS)
    if overrides:
        stubs.update(overrides)
    with tempfile.TemporaryDirectory() as td:
        for rel, content in stubs.items():
            path = os.path.join(td, rel)
            os.makedirs(os.path.dirname(path), exist_ok=True)
            with open(path, "w") as fh:
                fh.write(content)
        src = os.path.join(td, "harness.cpp")
        exe = os.path.join(td, "harness")
        with open(src, "w") as fh:
            fh.write(PREAMBLE + "int main() {\n" + main_body + "\n" + marker + "\nreturn 0;\n}\n")
        proc = subprocess.run(
            ["g++", "-std=c++17", "-Wall", "-Werror", "-DUSE_NETWORK", *extra_flags,
             src, *COMPONENT_CPP_PATHS, "-o", exe, f"-I{td}", f"-I{COMP}"],
            capture_output=True, text=True)
        assert proc.returncode == 0, f"compile failed:\n{proc.stderr}"
        proc = subprocess.run([exe], capture_output=True, text=True)
        assert proc.returncode == 0, f"harness failed:\n{proc.stdout}\n{proc.stderr}"
        assert OUT in proc.stdout


MARK = '  printf("safeguard runtime ok\\n");'
OUT = "safeguard runtime ok"

# Capture transmitted bytes so the pre-TX latch gate tests can distinguish an
# ACK (0x06) from a real encoded NIBE write (10 bytes).
TX_UART_STUB = r"""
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
STUBS["esphome/components/uart/uart.h"] = TX_UART_STUB


def test_save_load_reboot_and_model_binding():
    _compile_and_run(r"""
{
  reset_all();
  TestHW hw;
  make_guardian(hw, "F750", {47011, 47041, 47370});
  assert(hw.security_mode() == SecurityMode::CONTROL);

  SafeguardConfig entries[3] = {
      {47011, 0, 60},    // bounded number fallback 0, 1 minute
      {47041, 1, 120},   // select fallback 1
      {47370, 1, 180},   // switch fallback 1
  };
  assert(hw.save_safeguards(entries, 3));

  HeatWhisperSafeguards rec = load_safeguards_nvs();
  assert(rec.version == 1 && rec.count == 3);
  assert(std::strcmp(rec.model, "F750") == 0);
  assert(rec.entries[0].addr == 47011 && rec.entries[0].fallback_raw == 0);
  assert(rec.entries[0].timeout_sec == 60 && rec.entries[0].latched == 0);

  // Reboot: exact config and (absence of) latch survive, entries turn active.
  reset_app();
  TestHW rebooted;
  make_guardian(rebooted, "F750", {47011, 47041, 47370});
  assert(rebooted.safeguards_.size() == 3);
  PickerSnapshot snap;
  rebooted.snapshot_for_picker(&snap);
  assert(snap.safeguard_count == 3);
  assert(snap_find(snap, 47011)->active && snap_find(snap, 47011)->fallback_raw == 0);
  assert(snap_find(snap, 47011)->timeout_sec == 60 && !snap_find(snap, 47011)->latched);
  assert(snap_find(snap, 47041)->active && snap_find(snap, 47041)->fallback_raw == 1);
  assert(snap_find(snap, 47370)->active && snap_find(snap, 47370)->fallback_raw == 1);

  // Persist a latch directly (Task 4 owns the real latch path), then reboot:
  // the latch survives the reboot.
  rec = load_safeguards_nvs();
  for (uint16_t i = 0; i < rec.count; i++)
    if (rec.entries[i].addr == 47011) rec.entries[i].latched = 1;
  store_safeguards(rec);
  reset_app();
  TestHW latched;
  make_guardian(latched, "F750", {47011, 47041, 47370});
  assert(latched.safeguards_.size() == 3);
  PickerSnapshot latch_snap;
  latched.snapshot_for_picker(&latch_snap);
  assert(snap_find(latch_snap, 47011)->latched);

  // Model binding: a record saved under F750 is preserved but never activated
  // when the pump is a different model.
  reset_all();
  {
    TestHW saver;
    make_guardian(saver, "F750", {47011});
    SafeguardConfig one[1] = {{47011, 2, 60}};
    assert(saver.save_safeguards(one, 1));
  }
  reset_app();
  store_grant(valid_grant("F1345"));
  store_selection(make_selection({47011}));
  TestHW other;
  other.set_api_provisioned_for_test(true);
  other.set_model("F1345");
  other.setup();
  assert(other.security_mode() == SecurityMode::CONTROL);
  HeatWhisperSafeguards kept = load_safeguards_nvs();
  assert(kept.version == 1 && kept.count == 1 && std::strcmp(kept.model, "F750") == 0);
  assert(other.safeguards_.empty());  // not activated on model mismatch
  assert(other.safeguard_external_write_allowed(47011));
  PickerSnapshot preserved;
  other.snapshot_for_picker(&preserved);
  assert(preserved.safeguard_count == 1 && !preserved.safeguards[0].active);
}
""", MARK)


def test_reboot_model_and_selection_validation():
    _compile_and_run(r"""
{
  // Corrupt records never activate a safeguard; failure is silent (no deletion).
  {
    reset_all();
    HeatWhisperSafeguards r = rec1(47011, 0, 60);
    r.version = 99;
    store_safeguards(r);
    TestHW hw;
    make_guardian(hw, "F750", {47011});
    assert(hw.safeguards_.empty());
  }
  {
    reset_all();
    HeatWhisperSafeguards r = rec1(47011, 0, 60);
    r.count = 51;
    store_safeguards(r);
    TestHW hw;
    make_guardian(hw, "F750", {47011});
    assert(hw.safeguards_.empty());
  }
  {
    reset_all();
    HeatWhisperSafeguards r = rec1(47011, 0, 60);
    std::memset(r.model, 'X', sizeof(r.model));  // no NUL terminator
    store_safeguards(r);
    TestHW hw;
    make_guardian(hw, "F750", {47011});
    assert(hw.safeguards_.empty());
  }
  {
    reset_all();
    HeatWhisperSafeguards r = rec1(47011, 0, 60);
    r.count = 2;
    r.entries[1] = r.entries[0];  // duplicate address
    store_safeguards(r);
    TestHW hw;
    make_guardian(hw, "F750", {47011});
    assert(hw.safeguards_.empty());
  }
  // Timeout bounds fail closed; boundary values are accepted.
  {
    reset_all();
    store_safeguards(rec1(47011, 0, 59));
    TestHW hw;
    make_guardian(hw, "F750", {47011});
    assert(hw.safeguards_.empty());
  }
  {
    reset_all();
    store_safeguards(rec1(47011, 0, 2592001));
    TestHW hw;
    make_guardian(hw, "F750", {47011});
    assert(hw.safeguards_.empty());
  }
  {
    reset_all();
    store_safeguards(rec1(47011, 0, 2592000));
    TestHW hw;
    make_guardian(hw, "F750", {47011});
    assert(hw.safeguards_.size() == 1);
  }
  // Invalid fallbacks (number out of range, select option no longer declared).
  {
    reset_all();
    store_safeguards(rec1(47011, 1000, 60));
    TestHW hw;
    make_guardian(hw, "F750", {47011});
    assert(hw.safeguards_.empty());
  }
  {
    reset_all();
    store_safeguards(rec1(47041, 3, 60));  // "3" not a declared Comfort option
    TestHW hw;
    make_guardian(hw, "F750", {47041});
    assert(hw.safeguards_.empty());
  }
  // Unselected register: saved but not in the writable selection.
  {
    reset_all();
    store_safeguards(rec1(48132, 0, 60));
    TestHW hw;
    make_guardian(hw, "F750", {47011});  // 48132 not selected
    assert(hw.safeguards_.empty());
    assert(hw.safeguard_external_write_allowed(48132));
  }
  // Selected but read-only register carries no write path to guard.
  {
    reset_all();
    store_safeguards(rec1(47011, 0, 60));
    store_grant(valid_grant("F750"));
    store_selection(make_selection({47011}, uint64_t{1} << 0));  // ro bit set
    TestHW hw;
    hw.set_api_provisioned_for_test(true);
    hw.set_model("F750");
    hw.setup();
    assert(hw.security_mode() == SecurityMode::CONTROL);
    assert(hw.safeguards_.empty());
  }
}
""", MARK)


def test_fallback_validation_by_entity_kind():
    _compile_and_run(r"""
{
  TestHW hw;
  assert(hw.activate_model_("F750"));

  // Switch: only 0/1.
  assert(hw.safeguard_fallback_allowed(47370, 0));
  assert(hw.safeguard_fallback_allowed(47370, 1));
  assert(!hw.safeguard_fallback_allowed(47370, 2));
  assert(!hw.safeguard_fallback_allowed(47370, -1));

  // Select: only declared raw options.
  assert(hw.safeguard_fallback_allowed(47041, 0));
  assert(hw.safeguard_fallback_allowed(47041, 1));
  assert(hw.safeguard_fallback_allowed(47041, 2));
  assert(hw.safeguard_fallback_allowed(47041, 4));
  assert(!hw.safeguard_fallback_allowed(47041, 3));
  assert(!hw.safeguard_fallback_allowed(47041, 5));
  assert(hw.safeguard_fallback_allowed(48132, 0));
  assert(!hw.safeguard_fallback_allowed(48132, 5));

  // Bounded number: catalog min/max.
  assert(hw.safeguard_fallback_allowed(47011, -10));
  assert(hw.safeguard_fallback_allowed(47011, 10));
  assert(!hw.safeguard_fallback_allowed(47011, -11));
  assert(!hw.safeguard_fallback_allowed(47011, 11));

  // Unclamped number (45171) is ineligible regardless of value.
  assert(!hw.safeguard_fallback_allowed(45171, 0));
  assert(!hw.safeguard_fallback_allowed(45171, 100));

  // Read-only sensor is ineligible.
  assert(!hw.safeguard_fallback_allowed(40004, 0));
}
""", MARK)


def test_latch_preserved_on_edit_and_removed_on_disable():
    _compile_and_run(r"""
{
  reset_all();
  TestHW hw;
  make_guardian(hw, "F750", {47011, 47041});
  SafeguardConfig e[2] = {{47011, 0, 60}, {47041, 1, 120}};
  assert(hw.save_safeguards(e, 2));

  // Latch 47011 in NVS, then reboot so the in-memory record carries the latch.
  HeatWhisperSafeguards rec = load_safeguards_nvs();
  assert(rec.count == 2);
  for (uint16_t i = 0; i < rec.count; i++)
    if (rec.entries[i].addr == 47011) rec.entries[i].latched = 1;
  store_safeguards(rec);
  reset_app();
  TestHW booted;
  make_guardian(booted, "F750", {47011, 47041});
  assert(booted.saved_safeguards_.count == 2);

  // Editing the same address preserves its latch.
  SafeguardConfig edited[2] = {{47011, 5, 300}, {47041, 1, 60}};
  assert(booted.save_safeguards(edited, 2));
  rec = load_safeguards_nvs();
  assert(rec.count == 2);
  const SafeguardStoredEntry *e11 = nullptr;
  for (uint16_t i = 0; i < rec.count; i++)
    if (rec.entries[i].addr == 47011) e11 = &rec.entries[i];
  assert(e11 != nullptr);
  assert(e11->latched == 1 && e11->fallback_raw == 5 && e11->timeout_sec == 300);

  // Omitting the address deliberately removes it (and its latch).
  SafeguardConfig only41[1] = {{47041, 2, 60}};
  assert(booted.save_safeguards(only41, 1));
  rec = load_safeguards_nvs();
  assert(rec.count == 1 && rec.entries[0].addr == 47041 && rec.entries[0].latched == 0);

  // Prune: a newly read-only register loses its saved safeguard.
  SafeguardConfig both[2] = {{47011, 0, 60}, {47041, 1, 60}};
  assert(booted.save_safeguards(both, 2));
  uint16_t sel2[2] = {47011, 47041};
  assert(booted.save_selection(sel2, 2, uint64_t{1} << 1));
  rec = load_safeguards_nvs();
  assert(rec.count == 1 && rec.entries[0].addr == 47011);

  // Prune: an unselected register also loses its saved safeguard.
  assert(booted.save_safeguards(both, 2));
  uint16_t sel1[1] = {47011};
  assert(booted.save_selection(sel1, 1, 0));
  rec = load_safeguards_nvs();
  assert(rec.count == 1 && rec.entries[0].addr == 47011);
}
""", MARK)


def test_external_gate_before_initial_readback_and_when_latched():
    _compile_and_run(r"""
{
  reset_all();
  TestHW hw;
  make_guardian(hw, "F750", {47041});
  SafeguardConfig e[1] = {{47041, 1, 60}};
  assert(hw.save_safeguards(e, 1));

  reset_app();
  TestHW ng;  // guard active after reboot
  make_guardian(ng, "F750", {47041});
  ng.record_bus_success_();
  assert(ng.safeguards_.size() == 1);

  // UNINITIALIZED (no authoritative readback yet): external write rejected.
  assert(!ng.safeguard_external_write_allowed(47041));
  assert(ng.queue_write(47041, 2) == QueueResult::DROPPED_LATCHED);
  assert(ng.writes_.empty());

  // SAFE: an authoritative readback equal to the fallback permits writes.
  ng.safeguards_[0].timer.observe(1, stub_millis);
  assert(ng.safeguards_[0].timer.phase() == SafeguardPhase::SAFE);
  assert(ng.safeguard_external_write_allowed(47041));
  assert(ng.queue_write(47041, 2) == QueueResult::ENQUEUED);
  ng.writes_.pop_sent();

  // OVERRIDE: a non-fallback readback still permits writes until timeout.
  ng.safeguards_[0].timer.observe(2, stub_millis);
  assert(ng.safeguards_[0].timer.phase() == SafeguardPhase::OVERRIDE);
  assert(ng.safeguard_external_write_allowed(47041));

  // Timer expiry latches; external writes are rejected again.
  stub_millis += 60001;
  assert(ng.safeguards_[0].timer.tick(stub_millis));
  assert(ng.safeguards_[0].timer.latched());
  assert(!ng.safeguard_external_write_allowed(47041));
  assert(ng.queue_write(47041, 2) == QueueResult::DROPPED_LATCHED);
  assert(ng.writes_.empty());

  // SAFEGUARD_RESTORE bypasses only the latch gate (still passed policy).
  assert(ng.queue_write(47041, 1, true, WriteSource::SAFEGUARD_RESTORE) == QueueResult::ENQUEUED);
  assert(ng.writes_.size() == 1 && ng.writes_.front().source == WriteSource::SAFEGUARD_RESTORE);
}
""", MARK)


def test_nvs_save_failure_is_truthful():
    _compile_and_run(r"""
{
  reset_all();
  TestHW hw;
  make_guardian(hw, "F750", {47011});
  SafeguardConfig e0[1] = {{47011, 0, 60}};
  assert(hw.save_safeguards(e0, 1));

  // Latch and reboot so the running component holds a latched safeguard.
  HeatWhisperSafeguards rec = load_safeguards_nvs();
  rec.entries[0].latched = 1;
  store_safeguards(rec);
  reset_app();
  TestHW latched;
  make_guardian(latched, "F750", {47011});
  latched.record_bus_success_();
  assert(latched.safeguards_.size() == 1 && latched.safeguards_[0].timer.latched());

  // Force the next NVS save to fail; the edit must be rejected truthfully.
  stub_pref_save_fails = true;
  SafeguardConfig bad[1] = {{47011, 5, 300}};
  assert(!latched.save_safeguards(bad, 1));

  // Previous saved configuration is untouched.
  rec = load_safeguards_nvs();
  assert(rec.count == 1 && rec.entries[0].fallback_raw == 0);
  assert(rec.entries[0].timeout_sec == 60 && rec.entries[0].latched == 1);
  // Active runtime is untouched and the loaded latch still gates writes.
  assert(latched.safeguards_.size() == 1 && latched.safeguards_[0].fallback_raw == 0);
  assert(!latched.safeguard_external_write_allowed(47011));
  assert(latched.queue_write(47011, 9) == QueueResult::DROPPED_LATCHED);
  // The picker snapshot reports the failed persist.
  PickerSnapshot snap;
  latched.snapshot_for_picker(&snap);
  assert(snap_find(snap, 47011)->persist_failed);
}
""", MARK)


def test_invalid_latched_entry_fails_closed():
    _compile_and_run(r"""
{
  // A persisted latched entry whose fallback became invalid (catalog change)
  // can no longer authorize a restoration but must still reject external writes.
  reset_all();
  HeatWhisperSafeguards r = rec1(47011, 1000, 60);  // 1000 outside [-10,10]
  r.entries[0].latched = 1;
  store_safeguards(r);
  TestHW hw;
  make_guardian(hw, "F750", {47011});
  assert(stub_warning_count == 1);
  hw.record_bus_success_();
  assert(hw.safeguards_.empty());                       // no restoration runtime
  assert(hw.safeguard_blocked_.size() == 1 && hw.safeguard_blocked_[0] == 47011);
  assert(!hw.safeguard_external_write_allowed(47011));  // fail closed
  assert(hw.queue_write(47011, 5) == QueueResult::DROPPED_LATCHED);
  assert(hw.writes_.empty());
}
{
  // Same for a latched entry whose timeout became invalid.
  reset_all();
  HeatWhisperSafeguards r = rec1(47011, 0, 59);
  r.entries[0].latched = 1;
  store_safeguards(r);
  TestHW hw;
  make_guardian(hw, "F750", {47011});
  assert(stub_warning_count == 1);
  hw.record_bus_success_();
  assert(hw.safeguards_.empty());
  assert(hw.safeguard_blocked_.size() == 1);
  assert(!hw.safeguard_external_write_allowed(47011));
}
{
  // An unlatched invalid entry is disabled and logged: no restore, no gate.
  reset_all();
  store_safeguards(rec1(47011, 1000, 60));  // latched == 0
  TestHW hw;
  make_guardian(hw, "F750", {47011});
  assert(stub_warning_count == 1);
  assert(hw.safeguards_.empty() && hw.safeguard_blocked_.empty());
  assert(hw.safeguard_external_write_allowed(47011));
}
""", MARK)


def test_prune_nvs_failure_is_truthful():
    _compile_and_run(r"""
{
  reset_all();
  TestHW hw;
  make_guardian(hw, "F750", {47011, 47041});
  SafeguardConfig e[2] = {{47011, 0, 60}, {47041, 1, 60}};
  assert(hw.save_safeguards(e, 2));
  assert(hw.saved_safeguards_.count == 2);

  // Fail only safeguard NVS writes; the selection write still succeeds, then
  // prune must fail the whole save_selection truthfully.
  stub_pref_save_fail_type = HW_SAFEGUARD_TYPE;
  uint16_t sel2[2] = {47011, 47041};  // 47041 becomes read-only -> prune required
  assert(!hw.save_selection(sel2, 2, uint64_t{1} << 1));

  // Saved safeguard config unchanged and consistent with NVS (no half-prune).
  assert(hw.saved_safeguards_.count == 2);
  HeatWhisperSafeguards rec = load_safeguards_nvs();
  assert(rec.count == 2 && rec.entries[0].addr == 47011 && rec.entries[1].addr == 47041);
  PickerSnapshot snap;
  hw.snapshot_for_picker(&snap);
  assert(snap.safeguard_count == 2);
  const PickerSafeguardSnapshot *p = snap_find(snap, 47041);
  assert(p != nullptr && p->persist_failed);
}
""", MARK)


def test_optimizer_preset_prune_failure_is_logged():
    _compile_and_run(r"""
{
  reset_all();
  TestHW hw;
  make_guardian(hw, "F750", {47537});
  SafeguardConfig e[1] = {{47537, 0, 60}};
  assert(hw.save_safeguards(e, 1));
  assert(hw.saved_safeguards_.count == 1);

  // Fail only safeguard persistence; optimizer preset still activates control,
  // logs the prune failure, and leaves the prior saved safeguard intact.
  stub_pref_save_fail_type = HW_SAFEGUARD_TYPE;
  assert(hw.enable_control("F750", 0, HW_FW_VERSION, "optimizer"));
  assert(stub_warning_count == 1);
  assert(hw.saved_safeguards_.count == 1 &&
         hw.saved_safeguards_.entries[0].addr == 47537);
  HeatWhisperSafeguards rec = load_safeguards_nvs();
  assert(rec.count == 1 && rec.entries[0].addr == 47537);
  assert(hw.safeguard_persist_failed_);
}
""", MARK)


def test_clear_safeguards_without_active_model():
    _compile_and_run(r"""
{
  // count 0 + nullptr clears the record even with no known active model.
  reset_all();
  TestHW hw;  // never setup: active_model() == nullptr
  assert(hw.active_model() == nullptr);
  assert(hw.save_safeguards(nullptr, 0));
  HeatWhisperSafeguards rec = load_safeguards_nvs();
  assert(rec.version == 0 && rec.count == 0);
  assert(hw.saved_safeguards_.count == 0);
}
{
  // Clearing with a known model also removes existing entries.
  reset_all();
  TestHW hw;
  make_guardian(hw, "F750", {47011});
  SafeguardConfig e[1] = {{47011, 0, 60}};
  assert(hw.save_safeguards(e, 1));
  assert(load_safeguards_nvs().count == 1);
  assert(hw.save_safeguards(nullptr, 0));
  assert(load_safeguards_nvs().count == 0);
}
""", MARK)


def test_model_mismatch_does_not_seed_latch():
    _compile_and_run(r"""
{
  reset_all();
  TestHW hw;
  make_guardian(hw, "F750", {47011});
  SafeguardConfig e[1] = {{47011, 0, 60}};
  assert(hw.save_safeguards(e, 1));
  HeatWhisperSafeguards rec = load_safeguards_nvs();
  rec.entries[0].latched = 1;
  store_safeguards(rec);
  reset_app();
  TestHW f750;
  make_guardian(f750, "F750", {47011});
  assert(f750.saved_safeguards_.entries[0].latched == 1);

  // Switch the active model without rebooting; a save for the new model must
  // not carry the latch over from the F750-bound record.
  assert(f750.activate_model_("F1345"));
  SafeguardConfig e2[1] = {{47011, 2, 60}};
  assert(f750.save_safeguards(e2, 1));
  rec = load_safeguards_nvs();
  assert(rec.count == 1 && std::strcmp(rec.model, "F1345") == 0);
  assert(rec.entries[0].addr == 47011 && rec.entries[0].latched == 0);
}
""", MARK)


def test_pre_tx_latch_gate_and_restore_policy():
    _compile_and_run(r"""
{
  reset_all();
  TestHW hw;
  make_guardian(hw, "F750", {47041});
  SafeguardConfig e[1] = {{47041, 1, 60}};
  assert(hw.save_safeguards(e, 1));
  reset_app();
  TestHW ng;
  make_guardian(ng, "F750", {47041});
  ng.record_bus_success_();
  assert(ng.safeguards_.size() == 1);

  // SAFE: queue an external write while it is still allowed (pending, not yet TX).
  ng.safeguards_[0].timer.observe(1, stub_millis);
  assert(ng.safeguards_[0].timer.phase() == SafeguardPhase::SAFE);
  assert(ng.queue_write(47041, 2) == QueueResult::ENQUEUED);
  assert(ng.writes_.size() == 1);

  // Latch before the write is transmitted.
  ng.safeguards_[0].timer.observe(2, stub_millis);  // OVERRIDE
  stub_millis += 60001;
  assert(ng.safeguards_[0].timer.tick(stub_millis));  // LATCHED
  assert(ng.safeguards_[0].timer.latched());

  // Drive the 0x6B write slot: the pre-TX guard must drop the stale external
  // write (ACK only, no encoded write) and release the per-register cooldown.
  std::vector<uint8_t> slot = {0x5C, 0x00, 0x20, 0x6B, 0x00, 0x00};
  slot.back() = nibe::calc_crc_5c(slot.data());
  stub_tx_bytes.clear();
  ng.on_frame_(slot.data(), (uint8_t) slot.size());
  assert(ng.writes_.empty());
  assert(stub_tx_bytes.size() == 1);  // ACK only
  assert(!ng.writes_.is_cooling_down(47041, stub_millis));  // cooldown released

  // A SAFEGUARD_RESTORE queued while latched bypasses only the latch gate and
  // is actually encoded and transmitted.
  assert(ng.queue_write(47041, 1, true, WriteSource::SAFEGUARD_RESTORE) == QueueResult::ENQUEUED);
  stub_tx_bytes.clear();
  ng.on_frame_(slot.data(), (uint8_t) slot.size());
  uint8_t exp[10];
  nibe::encode_write(47041, 1, exp);
  assert(ng.writes_.empty());
  assert(stub_tx_bytes == std::vector<uint8_t>(exp, exp + 10));
}
{
  // SAFEGUARD_RESTORE still fails normal policy (stale bus here), before any
  // latch consideration.
  reset_all();
  TestHW hw2;
  make_guardian(hw2, "F750", {47041});
  SafeguardConfig e2[1] = {{47041, 1, 60}};
  assert(hw2.save_safeguards(e2, 1));
  reset_app();
  TestHW stale;
  make_guardian(stale, "F750", {47041});
  assert(!stale.bus_healthy());  // no record_bus_success_ yet
  assert(stale.queue_write(47041, 1, true, WriteSource::SAFEGUARD_RESTORE)
         == QueueResult::DROPPED_UNAUTHORIZED);
  assert(stale.writes_.empty());
}
""", MARK, {"esphome/components/uart/uart.h": TX_UART_STUB})


def test_safe_readback_stops_timer_and_restarts_full_timeout():
    _compile_and_run(r"""
{
  reset_all();
  TestHW hw;
  boot_one(hw);  // 47011 fallback 0, 60 seconds
  hw.on_value(47011, 0.0f);
  assert(hw.safeguards_[0].timer.phase() == SafeguardPhase::SAFE);

  stub_millis = 1000;
  hw.on_value(47011, 5.0f);
  assert(hw.safeguards_[0].timer.phase() == SafeguardPhase::OVERRIDE);
  stub_millis = 10000;
  assert(hw.queue_write(47011, 6) == QueueResult::ENQUEUED);
  hw.on_value(47011, 6.0f);
  stub_millis = 30000;
  assert(hw.queue_write(47011, 7) == QueueResult::COALESCED);
  hw.on_value(47011, 7.0f);
  assert(hw.safeguards_[0].timer.remaining_seconds(stub_millis) == 31);

  // An actual safe readback stops the old deadline, not merely the request.
  stub_millis = 55000;
  hw.on_value(47011, 0.0f);
  assert(hw.safeguards_[0].timer.phase() == SafeguardPhase::SAFE);
  stub_millis = 70000;  // beyond the old 61000 ms deadline
  hw.loop();
  assert(!hw.safeguards_[0].timer.latched());
  assert(hw.safeguards_[0].restore == RestorePhase::IDLE);

  // A later override receives a complete new timeout.
  hw.on_value(47011, 5.0f);
  assert(hw.safeguards_[0].timer.phase() == SafeguardPhase::OVERRIDE);
  stub_millis = 100000;
  hw.record_bus_success_();
  assert(hw.queue_write(47011, 0) == QueueResult::COALESCED);
  assert(hw.safeguards_[0].timer.phase() == SafeguardPhase::OVERRIDE);
  stub_millis = 129999;
  hw.loop();
  assert(!hw.safeguards_[0].timer.latched());
  stub_millis = 130000;
  hw.loop();
  assert(hw.safeguards_[0].timer.latched());
  assert(load_safeguards_nvs().entries[0].latched == 1);
  assert(hw.writes_.size() == 1);
  assert(hw.writes_.front().source == WriteSource::SAFEGUARD_RESTORE);
  assert(hw.writes_.front().raw == 0);
}
""", MARK, {"esphome/components/uart/uart.h": TX_UART_STUB})


def test_safe_readback_cancels_pending_restore():
    _compile_and_run(r"""
{
  reset_all();
  TestHW hw;
  boot_one(hw);
  hw.on_value(47011, 0.0f);
  hw.on_value(47011, 5.0f);
  stub_millis = 60000;
  hw.loop();
  assert(hw.safeguards_[0].timer.latched());
  assert(hw.safeguards_[0].restore == RestorePhase::QUEUED);
  assert(hw.writes_.size() == 1);

  hw.on_value(47011, 0.0f);  // authoritative readback, not a requested write
  assert(hw.safeguards_[0].timer.latched());  // manual recovery is still required
  assert(hw.safeguards_[0].restore == RestorePhase::IDLE);
  assert(hw.writes_.empty());
  assert(load_safeguards_nvs().entries[0].latched == 1);
  assert(!hw.safeguard_external_write_allowed(47011));
  text_sensor::TextSensor *status = find_text("Heat Offset S1 Safeguard");
  assert(status != nullptr && status->state == "latched: reset available");
  hw.loop();
  assert(hw.writes_.empty());  // safe value must not trigger another restoration
}
""", MARK, {"esphome/components/uart/uart.h": TX_UART_STUB})


def test_latch_blocks_entry_and_pre_tx_race():
    _compile_and_run(r"""
{
  reset_all();
  TestHW hw;
  boot_one(hw);
  HeatWhisperNumber number;
  number.set_parent(&hw);
  number.set_register(47011);
  hw.add_number(&number);
  hw.on_value(47011, 0.0f);
  assert(number.publish_count == 1 && number.state == 0.0f);

  number.control(5.0f);  // queued while SAFE; must not publish optimistically
  assert(number.publish_count == 1 && number.state == 0.0f);
  hw.on_value(47011, 5.0f);  // starts OVERRIDE from an actual readback
  assert(number.publish_count == 2 && number.state == 5.0f);
  number.control(7.0f);
  assert(number.publish_count == 2 && number.state == 5.0f);

  // Expire with a stale bus so the pre-existing external request stays queued.
  stub_millis = 120000;
  hw.loop();
  assert(hw.safeguards_[0].timer.latched());
  assert(load_safeguards_nvs().entries[0].latched == 1);
  assert(number.publish_count == 2 && number.state == 5.0f);

  // A healthy bus alone must not let the stale external request through.
  hw.record_bus_success_();
  assert(hw.queue_write(47011, 9) == QueueResult::DROPPED_LATCHED);
  assert(number.publish_count == 2 && number.state == 5.0f);
  drive_write_slot(hw);
  assert(stub_tx_bytes == std::vector<uint8_t>{0x06});
  assert(hw.writes_.empty());
  assert(number.publish_count == 2 && number.state == 5.0f);

  // Only the internal fallback restoration may now transmit.
  stub_millis += 1000;
  hw.record_bus_success_();
  hw.loop();
  assert(hw.safeguards_[0].restore == RestorePhase::QUEUED);
  drive_write_slot(hw);
  assert_last_tx_write(47011, 0);
  assert(hw.safeguards_[0].restore == RestorePhase::SENT);
  assert(number.publish_count == 2 && number.state == 5.0f);
}
""", MARK, {"esphome/components/uart/uart.h": TX_UART_STUB})


def test_nvs_failure_stays_latched():
    _compile_and_run(r"""
{
  reset_all();
  TestHW hw;
  boot_one(hw);
  hw.on_value(47011, 0.0f);
  hw.on_value(47011, 5.0f);
  stub_pref_save_fail_type = HW_SAFEGUARD_TYPE;
  stub_millis = 60000;
  hw.loop();
  assert(hw.safeguards_[0].timer.latched());
  assert(hw.safeguard_persist_failed_);
  assert(hw.saved_safeguards_.entries[0].latched == 0);
  assert(load_safeguards_nvs().entries[0].latched == 0);
  assert(!hw.safeguard_external_write_allowed(47011));
  text_sensor::TextSensor *status = find_text("Heat Offset S1 Safeguard");
  assert(status != nullptr && status->state == "latched: state save failed");

  // A failed clear cannot turn the in-RAM latch or write gate off.
  hw.on_value(47011, 0.0f);
  assert(hw.safeguard_recovery_action(47011) == SafeguardRecoveryResult::SAVE_FAILED);
  assert(hw.safeguards_[0].timer.latched());
  assert(!hw.safeguard_external_write_allowed(47011));
}
{
  // The persisted latch itself also survives a failed reset attempt.
  reset_all();
  TestHW hw;
  boot_one(hw, 47011, 0, 60, true);
  hw.on_value(47011, 0.0f);
  stub_pref_save_fail_type = HW_SAFEGUARD_TYPE;
  assert(hw.safeguard_recovery_action(47011) == SafeguardRecoveryResult::SAVE_FAILED);
  assert(load_safeguards_nvs().entries[0].latched == 1);
  assert(hw.safeguards_[0].timer.latched());
}
""", MARK, {"esphome/components/uart/uart.h": TX_UART_STUB})


def test_reboot_with_latch_or_unknown_override():
    _compile_and_run(r"""
{
  reset_all();
  TestHW hw;
  boot_one(hw, 47011, 0, 60, true);
  hw.on_value(47011, 0.0f);
  assert(hw.safeguards_[0].timer.latched());
  hw.loop();
  assert(hw.writes_.empty());

  // Reboot/OTA reconstruction retains the latch even with a safe readback.
  reset_app();
  TestHW rebooted;
  make_guardian(rebooted, "F750", {47011});
  rebooted.record_bus_success_();
  assert(rebooted.safeguards_[0].timer.latched());
  rebooted.on_value(47011, 0.0f);
  assert(rebooted.safeguards_[0].timer.latched());
  assert(rebooted.queue_write(47011, 5) == QueueResult::DROPPED_LATCHED);
}
{
  // Pre-boot override duration is unknowable: fail closed immediately instead
  // of granting a fresh timeout after the first non-fallback readback.
  reset_all();
  TestHW unknown;
  boot_one(unknown);
  unknown.on_value(47011, 5.0f);
  assert(unknown.safeguards_[0].timer.latched());
  assert(unknown.safeguards_[0].timer.phase() != SafeguardPhase::OVERRIDE);
  assert(load_safeguards_nvs().entries[0].latched == 1);
  unknown.loop();
  assert(unknown.safeguards_[0].restore == RestorePhase::QUEUED);
  assert(unknown.writes_.size() == 1);
}
""", MARK, {"esphome/components/uart/uart.h": TX_UART_STUB})


def test_restore_waits_for_bus_and_preserves_cooldown():
    _compile_and_run(r"""
{
  reset_all();
  TestHW stale;
  boot_one(stale);
  stale.on_value(47011, 0.0f);
  stale.on_value(47011, 5.0f);
  stub_millis = 120000;
  stale.loop();
  assert(stale.safeguards_[0].timer.latched());
  assert(!stale.bus_healthy());
  assert(stale.safeguards_[0].restore == RestorePhase::IDLE);
  assert(stale.writes_.empty());
  drive_write_slot(stale);
  assert(stub_tx_bytes == std::vector<uint8_t>{0x06});

  // Recovery queues exactly one restoration after the bounded pending delay.
  stub_millis += 1000;
  stale.record_bus_success_();
  stale.loop();
  assert(stale.safeguards_[0].restore == RestorePhase::QUEUED);
  assert(stale.writes_.size() == 1);
  drive_write_slot(stale);
  assert_last_tx_write(47011, 0);
  assert(stale.safeguards_[0].restore == RestorePhase::SENT);
  stale.loop();
  drive_write_slot(stale);
  assert(stub_tx_bytes == std::vector<uint8_t>{0x06});  // no repeated TX
}
{
  // A write late in an override can leave a real same-register cooldown when
  // the safeguard expires. The queued restoration must wait out all 60 seconds.
  reset_all();
  TestHW hw;
  boot_one(hw);
  hw.on_value(47011, 0.0f);
  hw.on_value(47011, 5.0f);
  stub_millis = 50000;
  hw.record_bus_success_();
  assert(hw.queue_write(47011, 6) == QueueResult::ENQUEUED);
  drive_write_slot(hw);
  assert_last_tx_write(47011, 6);
  assert(hw.writes_.is_cooling_down(47011, stub_millis));

  stub_millis = 60000;
  hw.loop();
  assert(hw.safeguards_[0].timer.latched());
  assert(hw.safeguards_[0].restore == RestorePhase::QUEUED);
  drive_write_slot(hw);
  assert(stub_tx_bytes == std::vector<uint8_t>{0x06});
  assert(hw.writes_.size() == 1);
  stub_millis = 109999;
  drive_write_slot(hw);
  assert(stub_tx_bytes == std::vector<uint8_t>{0x06});
  stub_millis = 110000;
  drive_write_slot(hw);
  assert_last_tx_write(47011, 0);
}
""", MARK, {"esphome/components/uart/uart.h": TX_UART_STUB})


def test_restore_rejection_timeout_and_manual_retry():
    _compile_and_run(r"""
{
  reset_all();
  TestHW hw;
  boot_one(hw);
  hw.on_value(47011, 0.0f);
  hw.on_value(47011, 5.0f);
  stub_millis = 60000;
  hw.loop();
  drive_write_slot(hw);
  assert_last_tx_write(47011, 0);
  assert(hw.safeguards_[0].restore == RestorePhase::SENT);

  reject_last_write(hw);
  assert(hw.safeguards_[0].restore == RestorePhase::FAILED);
  assert(hw.safeguards_[0].timer.latched());
  stub_millis += 1000;
  hw.loop();
  assert(hw.writes_.empty());  // transmitted failures never auto-retry

  assert(hw.safeguard_recovery_action(47011) == SafeguardRecoveryResult::RETRY_QUEUED);
  assert(hw.safeguards_[0].restore == RestorePhase::QUEUED);
  assert(hw.safeguards_[0].timer.latched());
  assert(hw.writes_.size() == 1);
  assert(hw.safeguard_recovery_action(47011) == SafeguardRecoveryResult::BUSY);
  assert(hw.writes_.size() == 1);
  drive_write_slot(hw);
  assert_last_tx_write(47011, 0);
  assert(hw.safeguards_[0].restore == RestorePhase::SENT);

  stub_millis += 59999;
  hw.loop();
  assert(hw.safeguards_[0].restore == RestorePhase::SENT);
  stub_millis += 1;
  hw.loop();
  assert(hw.safeguards_[0].restore == RestorePhase::FAILED);
  assert(hw.writes_.empty());
  stub_millis += 1000;
  hw.loop();
  assert(hw.safeguards_[0].restore == RestorePhase::FAILED);
  assert(hw.writes_.empty());
}
""", MARK, {"esphome/components/uart/uart.h": TX_UART_STUB})


def test_manual_reset_requires_fresh_safe_readback():
    _compile_and_run(r"""
{
  reset_all();
  TestHW hw;
  boot_one(hw, 47011, 0, 60, true);
  hw.on_value(47011, 0.0f);
  assert(hw.safeguards_[0].timer.latched());  // fallback alone never resets

  hw.disable_control();
  assert(hw.safeguard_recovery_action(47011) == SafeguardRecoveryResult::UNAUTHORIZED);
  assert(hw.safeguards_[0].timer.latched());
  hw.grant_ = valid_grant("F750");
  hw.grant_present_ = true;
  assert(hw.control_enabled());

  stub_millis = 120000;
  assert(!hw.bus_healthy());
  assert(hw.safeguard_recovery_action(47011) == SafeguardRecoveryResult::NOT_READY);
  assert(hw.safeguards_[0].timer.latched());

  hw.record_bus_success_();
  assert(hw.activate_model_("F1345"));
  assert(hw.safeguard_recovery_action(47011) == SafeguardRecoveryResult::UNAUTHORIZED);
  assert(hw.safeguards_[0].timer.latched());
  assert(hw.activate_model_("F750"));
  hw.grant_ = valid_grant("F750");
  hw.grant_present_ = true;
  hw.record_bus_success_();

  hw.on_value(47011, 5.0f);
  assert(hw.safeguard_recovery_action(47011) == SafeguardRecoveryResult::BUSY);
  assert(hw.safeguards_[0].timer.latched());
  assert(load_safeguards_nvs().entries[0].latched == 1);

  hw.on_value(47011, 0.0f);
  stub_pref_save_fail_type = HW_SAFEGUARD_TYPE;
  assert(hw.safeguard_recovery_action(47011) == SafeguardRecoveryResult::SAVE_FAILED);
  assert(hw.safeguards_[0].timer.latched());
  stub_pref_save_fail_type = 0;
  assert(hw.safeguard_recovery_action(47011) == SafeguardRecoveryResult::RESET);
  assert(!hw.safeguards_[0].timer.latched());
  assert(hw.safeguards_[0].timer.phase() == SafeguardPhase::SAFE);
  assert(load_safeguards_nvs().entries[0].latched == 0);
  assert(hw.queue_write(47011, 5) == QueueResult::ENQUEUED);
}
{
  reset_all();
  TestHW hw;
  boot_one(hw);
  hw.on_value(47011, 0.0f);
  assert(hw.safeguard_recovery_action(47011) == SafeguardRecoveryResult::NOT_LATCHED);
}
""", MARK, {"esphome/components/uart/uart.h": TX_UART_STUB})


def test_diagnostics_publish_only_on_change():
    _compile_and_run(r"""
{
  reset_all();
  TestHW hw;
  boot_one(hw);
  text_sensor::TextSensor *status = find_text("Heat Offset S1 Safeguard");
  button::Button *reset = find_button("Reset Heat Offset S1 Safeguard");
  assert(status != nullptr && reset != nullptr);
  assert(App.text_sensor_fields.size() == 1);
  assert(App.text_sensor_fields[0] ==
         ((uint32_t) ENTITY_CATEGORY_DIAGNOSTIC << ENTITY_FIELD_ENTITY_CATEGORY_SHIFT));
  assert(status->publish_count == 1 && status->state == "waiting for readback");
  hw.loop();
  hw.loop();
  assert(status->publish_count == 1);

  hw.on_value(47011, 0.0f);
  assert(status->publish_count == 2 && status->state == "safe");
  hw.loop();
  assert(status->publish_count == 2);
  hw.on_value(47011, 5.0f);
  assert(status->publish_count == 3 && status->state == "override active");
  stub_millis = 30000;
  hw.loop();
  assert(status->publish_count == 3);  // countdown is not an HA text state

  stub_millis = 60000;
  hw.loop();
  assert(status->publish_count == 4 && status->state == "latched: restore queued");
  drive_write_slot(hw);
  assert(status->publish_count == 5 && status->state == "latched: restore sent");
  reject_last_write(hw);
  assert(status->publish_count == 6 && status->state == "latched: restore failed");
  hw.on_value(47011, 0.0f);
  assert(status->publish_count == 7 && status->state == "latched: reset available");
  reset->press();
  assert(status->publish_count == 8 && status->state == "safe");
  assert(!hw.safeguards_[0].timer.latched());
  hw.loop();
  hw.loop();
  assert(status->publish_count == 8);
}
""", MARK, {"esphome/components/uart/uart.h": TX_UART_STUB})


def test_restore_full_queue_retries_without_failure():
    _compile_and_run(r"""
{
  reset_all();
  TestHW hw;
  boot_one(hw);
  hw.on_value(47011, 0.0f);
  hw.on_value(47011, 5.0f);
  const uint16_t addrs[4] = {47041, 47370, 47371, 47387};
  for (uint16_t addr : addrs)
    assert(hw.writes_.enqueue(addr, 1, true, false, WriteSource::SAFEGUARD_RESTORE)
           == QueueResult::ENQUEUED);
  assert(hw.writes_.size() == WriteQueue::kMaxPending);

  stub_millis = 60000;
  hw.loop();
  assert(hw.safeguards_[0].timer.latched());
  assert(hw.safeguards_[0].restore == RestorePhase::IDLE);
  assert(hw.writes_.size() == WriteQueue::kMaxPending);
  stub_millis = 60999;
  hw.loop();
  assert(hw.safeguards_[0].restore == RestorePhase::IDLE);
  hw.writes_.pop_failed();  // make one slot available
  stub_millis = 61000;
  hw.loop();
  assert(hw.safeguards_[0].restore == RestorePhase::QUEUED);
  assert(hw.writes_.size() == WriteQueue::kMaxPending);
}
""", MARK, {"esphome/components/uart/uart.h": TX_UART_STUB})


def test_restore_policy_denial_before_tx_stays_pending():
    _compile_and_run(r"""
{
  // A bus/policy race after pop_ready() is a pending delay, not a failed TX.
  reset_all();
  TestHW hw;
  boot_one(hw);
  hw.on_value(47011, 0.0f);
  hw.on_value(47011, 5.0f);
  stub_millis = 60000;
  hw.loop();
  assert(hw.safeguards_[0].restore == RestorePhase::QUEUED);
  stub_millis = 120000;
  drive_write_slot(hw);
  assert(stub_tx_bytes == std::vector<uint8_t>{0x06});
  assert(hw.safeguards_[0].restore == RestorePhase::IDLE);
  assert(hw.writes_.empty());
  stub_millis += 1000;
  hw.record_bus_success_();
  hw.loop();
  assert(hw.safeguards_[0].restore == RestorePhase::QUEUED);
}
{
  // CONTROL revocation drains the queue too; it must not strand restore=QUEUED.
  reset_all();
  TestHW revoked;
  boot_one(revoked);
  revoked.on_value(47011, 0.0f);
  revoked.on_value(47011, 5.0f);
  stub_millis = 60000;
  revoked.loop();
  assert(revoked.safeguards_[0].restore == RestorePhase::QUEUED);
  revoked.disable_control();
  assert(revoked.writes_.empty());
  assert(revoked.safeguards_[0].restore == RestorePhase::IDLE);
  revoked.grant_ = valid_grant("F750");
  revoked.grant_present_ = true;
  stub_millis += 1000;
  revoked.record_bus_success_();
  revoked.loop();
  assert(revoked.safeguards_[0].restore == RestorePhase::QUEUED);
}
""", MARK, {"esphome/components/uart/uart.h": TX_UART_STUB})


def test_latch_preserved_on_edit_after_save_failure():
    _compile_and_run(r"""
{
  reset_all();
  TestHW hw;
  boot_one(hw);
  hw.on_value(47011, 0.0f);
  hw.on_value(47011, 5.0f);
  stub_pref_save_fail_type = HW_SAFEGUARD_TYPE;
  stub_millis = 60000;
  hw.loop();
  assert(hw.safeguards_[0].timer.latched());
  assert(load_safeguards_nvs().entries[0].latched == 0);

  // The runtime latch is authoritative when a later config edit succeeds.
  stub_pref_save_fail_type = 0;
  SafeguardConfig edited[1] = {{47011, 2, 120}};
  assert(hw.save_safeguards(edited, 1));
  HeatWhisperSafeguards saved = load_safeguards_nvs();
  assert(saved.entries[0].fallback_raw == 2 && saved.entries[0].timeout_sec == 120);
  assert(saved.entries[0].latched == 1);
  assert(hw.safeguards_[0].timer.latched());
}
""", MARK, {"esphome/components/uart/uart.h": TX_UART_STUB})


def test_latch_save_preserves_other_unpersisted_latches():
    _compile_and_run(r"""
{
  reset_all();
  HeatWhisperSafeguards record = rec1(47011, 0, 60);
  record.count = 2;
  record.entries[1].addr = 47041;
  record.entries[1].fallback_raw = 1;
  record.entries[1].timeout_sec = 60;
  store_safeguards(record);
  TestHW hw;
  make_guardian(hw, "F750", {47011, 47041});
  hw.record_bus_success_();
  hw.on_value(47011, 0.0f);
  hw.on_value(47041, 1.0f);
  hw.on_value(47011, 5.0f);
  hw.on_value(47041, 2.0f);

  // A's latch save fails; B's immediately following save succeeds.
  stub_pref_save_fail_count = 1;
  stub_millis = 60000;
  hw.loop();
  assert(hw.safeguards_[0].timer.latched() && hw.safeguards_[1].timer.latched());
  HeatWhisperSafeguards saved = load_safeguards_nvs();
  assert(saved.entries[0].addr == 47011 && saved.entries[0].latched == 1);
  assert(saved.entries[1].addr == 47041 && saved.entries[1].latched == 1);
  assert(!hw.safeguard_persist_failed_);  // B's commit now persists A too

  reset_app();
  TestHW rebooted;
  make_guardian(rebooted, "F750", {47011, 47041});
  assert(rebooted.safeguards_[0].timer.latched());
  assert(rebooted.safeguards_[1].timer.latched());
}
""", MARK)


def test_manual_retry_full_queue_stays_failed():
    _compile_and_run(r"""
{
  reset_all();
  TestHW hw;
  boot_one(hw);
  hw.on_value(47011, 0.0f);
  hw.on_value(47011, 5.0f);
  stub_millis = 60000;
  hw.loop();
  drive_write_slot(hw);
  assert_last_tx_write(47011, 0);
  reject_last_write(hw);
  assert(hw.safeguards_[0].restore == RestorePhase::FAILED);

  const uint16_t addrs[4] = {47041, 47370, 47371, 47387};
  for (uint16_t addr : addrs)
    assert(hw.writes_.enqueue(addr, 1, true, false, WriteSource::SAFEGUARD_RESTORE)
           == QueueResult::ENQUEUED);
  assert(hw.safeguard_recovery_action(47011) == SafeguardRecoveryResult::BUSY);
  assert(hw.safeguards_[0].restore == RestorePhase::FAILED);
  assert(!hw.safeguards_[0].restore_delayed);

  for (int i = 0; i < 4; i++) hw.writes_.pop_failed();
  stub_millis += 1000;
  hw.record_bus_success_();
  hw.loop();
  assert(hw.safeguards_[0].restore == RestorePhase::FAILED);
  assert(hw.writes_.empty());  // rejected manual retry arms no automatic retry
  drive_write_slot(hw);
  assert(stub_tx_bytes == std::vector<uint8_t>{0x06});
}
""", MARK)


def test_duplicate_titles_get_unique_safeguard_entities():
    _compile_and_run(r"""
{
  reset_all();
  HeatWhisperSafeguards record = rec1(47537, 0, 60);
  record.count = 2;
  record.entries[1].addr = 49358;
  record.entries[1].fallback_raw = 0;
  record.entries[1].timeout_sec = 60;
  store_safeguards(record);
  TestHW hw;
  make_guardian(hw, "F750", {47537, 49358});  // both catalog titles: Night cooling
  assert(hw.safeguards_.size() == 2);
  assert(App.text_sensors.size() == 2);
  assert(App.text_sensors[0] == "Night cooling Safeguard");
  assert(App.text_sensors[0] != App.text_sensors[1]);
  assert(App.text_sensors[1].find("49358") != std::string::npos);
  assert(App.button_titles.size() == 3);  // two safeguards + alarm reset
  assert(App.button_titles[0] == "Reset Night cooling Safeguard");
  assert(App.button_titles[0] != App.button_titles[1]);
  assert(App.button_titles[1].find("49358") != std::string::npos);
  assert(App.text_sensor_hashes.size() == 2 && App.button_hashes.size() == 3);
  const uint32_t hashes[4] = {App.text_sensor_hashes[0], App.text_sensor_hashes[1],
                              App.button_hashes[0], App.button_hashes[1]};
  for (size_t i = 0; i < 4; i++)
    for (size_t j = i + 1; j < 4; j++) assert(hashes[i] != hashes[j]);
}
""", MARK)


def test_manual_reset_revalidates_changed_observation():
    _compile_and_run(r"""
{
  reset_all();
  TestHW hw;
  boot_one(hw, 47011, 0, 60, true);
  hw.on_value(47011, 0.0f);
  assert(hw.safeguards_[0].timer.latched());

  // Interleave a real non-fallback readback into the NVS clear. The clear must
  // be rejected and the persisted latch restored, never reported as RESET.
  stub_pref_save_hook = [&hw]() { hw.on_value(47011, 5.0f); };
  assert(hw.safeguard_recovery_action(47011) == SafeguardRecoveryResult::NOT_READY);
  assert(hw.safeguards_[0].timer.latched());
  assert(hw.safeguards_[0].timer.observed_raw() == 5);
  assert(load_safeguards_nvs().entries[0].latched == 1);
  assert(!hw.safeguard_external_write_allowed(47011));
  assert(!hw.safeguard_persist_failed_);  // rollback itself succeeded
}
""", MARK)


def test_missing_latch_record_sets_persist_failed():
    _compile_and_run(r"""
{
  reset_all();
  TestHW hw;
  boot_one(hw);
  assert(!hw.safeguard_persist_failed_);
  assert(!hw.persist_safeguard_latch_(47041, true));  // no such saved entry
  assert(hw.safeguard_persist_failed_);
  PickerSnapshot snap;
  hw.snapshot_for_picker(&snap);
  assert(snap_find(snap, 47011)->persist_failed);
}
""", MARK)


THREAD_TEXT_SENSOR_STUB = r"""
#pragma once
#include <chrono>
#include <condition_variable>
#include <mutex>
#include <string>
#include <thread>
namespace esphome {
inline std::mutex stub_text_mu;
inline std::condition_variable stub_text_cv;
inline bool stub_block_safe = false;
inline bool stub_safe_started = false;
inline bool stub_release_safe = false;
inline bool stub_override_done = false;
namespace text_sensor {
class TextSensor {
 public:
  virtual ~TextSensor() = default;
  std::string state;
  int publish_count{0};
  void publish_state(const char *value) { publish_state(std::string(value ? value : "")); }
  void publish_state(const std::string &value) {
    if (value == "safe" && stub_block_safe) {
      std::unique_lock<std::mutex> lk(stub_text_mu);
      stub_block_safe = false;
      stub_safe_started = true;
      stub_text_cv.notify_all();
      stub_text_cv.wait(lk, [] { return stub_release_safe; });
    }
    state = value;
    publish_count++;
    if (value == "override active") {
      {
        std::lock_guard<std::mutex> lk(stub_text_mu);
        stub_override_done = true;
      }
      stub_text_cv.notify_all();
    }
  }
};
}  // namespace text_sensor
}  // namespace esphome
"""


def test_diagnostics_publication_is_ordered():
    _compile_and_run(r"""
{
  reset_all();
  TestHW hw;
  boot_one(hw);
  text_sensor::TextSensor *status = find_text("Heat Offset S1 Safeguard");
  assert(status != nullptr && status->state == "waiting for readback");
  stub_block_safe = true;
  stub_safe_started = false;
  stub_release_safe = false;
  stub_override_done = false;

  std::thread first([&]() { hw.observe_safeguard_(47011, 0, 1); });
  {
    std::unique_lock<std::mutex> lk(stub_text_mu);
    assert(stub_text_cv.wait_for(lk, std::chrono::seconds(1),
                                 [] { return stub_safe_started; }));
  }
  std::thread second([&]() { hw.observe_safeguard_(47011, 5, 2); });
  {
    std::unique_lock<std::mutex> lk(stub_text_mu);
    // Broken publication lets the newer override finish while safe is blocked.
    (void) stub_text_cv.wait_for(lk, std::chrono::milliseconds(100),
                                 [] { return stub_override_done; });
    stub_release_safe = true;
  }
  stub_text_cv.notify_all();
  first.join();
  second.join();
  assert(status->state == "override active");
  assert(hw.safeguards_[0].published_status == "override active");
}
""", MARK, {"esphome/components/text_sensor/text_sensor.h": THREAD_TEXT_SENSOR_STUB},
    extra_flags=("-DHW_TEST_THREADS=1", "-pthread"))
