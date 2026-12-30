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
#include <map>
#include <vector>
namespace esphome {
inline std::map<uint32_t, std::vector<uint8_t>> &stub_pref_store() {
  static std::map<uint32_t, std::vector<uint8_t>> store;
  return store;
}
inline bool stub_pref_save_fails = false;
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
STUBS["esphome/core/preferences.h"] = PREFS_STUB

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
  using HeatWhisperComponent::record_bus_success_;
  using HeatWhisperComponent::writes_;
  using HeatWhisperComponent::safeguards_;
  using HeatWhisperComponent::saved_safeguards_;
};

[[maybe_unused]] static void reset_app() {
  App.sensors.clear(); App.numbers.clear(); App.switches.clear(); App.selects.clear(); App.buttons.clear();
  App.reboot_count = 0;
}

[[maybe_unused]] static void reset_all() {
  stub_pref_store().clear();
  stub_pref_save_fails = false;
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
"""


def _compile_and_run(main_body, marker):
    with tempfile.TemporaryDirectory() as td:
        for rel, content in STUBS.items():
            path = os.path.join(td, rel)
            os.makedirs(os.path.dirname(path), exist_ok=True)
            with open(path, "w") as fh:
                fh.write(content)
        src = os.path.join(td, "harness.cpp")
        exe = os.path.join(td, "harness")
        with open(src, "w") as fh:
            fh.write(PREAMBLE + "int main() {\n" + main_body + "\n" + marker + "\nreturn 0;\n}\n")
        proc = subprocess.run(
            ["g++", "-std=c++17", "-Wall", "-Werror", "-DUSE_NETWORK",
             src, *COMPONENT_CPP_PATHS, "-o", exe, f"-I{td}", f"-I{COMP}"],
            capture_output=True, text=True)
        assert proc.returncode == 0, f"compile failed:\n{proc.stderr}"
        proc = subprocess.run([exe], capture_output=True, text=True)
        assert proc.returncode == 0, f"harness failed:\n{proc.stdout}\n{proc.stderr}"
        assert OUT in proc.stdout


MARK = '  printf("safeguard runtime ok\\n");'
OUT = "safeguard runtime ok"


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
