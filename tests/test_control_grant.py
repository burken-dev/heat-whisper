# tests/test_control_grant.py — Task 3: control grant, effective mode, and
# device-side write authorization. Compiles the real component against minimal
# ESPHome stubs with an in-memory preference store so persistence/reboot and
# picker authorization are executed rather than only checked as source text.
import os
import subprocess
import tempfile

from tests.test_runtime_catalog import (
    COMPONENT_CPPS,
    COMPONENT_CPP_PATHS,
    STUBS as BASE_STUBS,
)

REPO = os.path.join(os.path.dirname(__file__), "..")
COMP = os.path.join(REPO, "components", "heatwhisper")
GRANT_H = os.path.join(COMP, "control_grant.h")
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
STUBS["esphome/components/web_server_base/web_server_base.h"] = STUBS[
    "esphome/components/web_server_base/web_server_base.h"
].replace(
    "  void init() {}\n  void add_handler(AsyncWebHandler *) {}\n",
    "  void init() {}\n"
    "  void add_handler(AsyncWebHandler *) { authenticated_handlers++; }\n"
    "  void add_handler_without_auth(AsyncWebHandler *) { unauthenticated_handlers++; }\n"
    "  int authenticated_handlers{0};\n"
    "  int unauthenticated_handlers{0};\n",
)

HARNESS = r"""
#include "heatwhisper.h"
#include "picker.h"
#include <cassert>
#include <cstdio>
#include <cstring>

using namespace esphome;
using namespace esphome::heatwhisper;

struct TestHW : HeatWhisperComponent {
  using HeatWhisperComponent::activate_model_;
  using HeatWhisperComponent::on_frame_;
  using HeatWhisperComponent::writes_;
};

struct TestPicker {
  web_server_base::WebServerBase base;
  HeatWhisperPickerHandler handler;
  explicit TestPicker(HeatWhisperComponent *p) : handler(&base, p) {}
  int post(const char *path, const std::map<std::string, std::string> &args) {
    return post_headers(path, args, {{"X-HeatWhisper-Request", "1"}});
  }
  int post_headers(const char *path, const std::map<std::string, std::string> &args,
                   const std::map<std::string, std::string> &headers) {
    AsyncWebServerRequest req;
    req.method_ = HTTP_POST;
    req.url_ = path;
    req.args_ = args;
    req.headers_ = headers;
    handler.handleRequest(&req);
    last_code_ = req.last_code_;
    last_body_ = req.last_body_;
    return last_code_;
  }
  std::string list_json() {
    AsyncWebServerRequest req;
    req.url_ = "/heatwhisper/registers";
    req.args_["format"] = "json";
    handler.handleRequest(&req);
    return req.last_body_;
  }
  int last_code_{0};
  std::string last_body_;
};

static std::string json_row(const std::string &j, const char *addr_key) {
  auto p = j.find(addr_key);
  if (p == std::string::npos) return "";
  return j.substr(p, j.find('}', p) - p);
}

static void reset_all() {
  stub_pref_store().clear();
  stub_millis = 0;
  App.sensors.clear(); App.numbers.clear(); App.switches.clear(); App.selects.clear(); App.buttons.clear();
  App.reboot_count = 0;
}

static size_t non_system_switches() {
  size_t n = 0;
  for (const auto &s : App.switches)
    if (s != "Unlock Register Picker") n++;
  return n;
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

static void store_selection(const HeatWhisperSelection &s) {
  auto pref = global_preferences->make_preference<HeatWhisperSelection>(HW_SEL_V2_TYPE, true);
  pref.save(&s);
}

static void store_selection_v1(const HeatWhisperSelectionV1 &s) {
  auto pref = global_preferences->make_preference<HeatWhisperSelectionV1>(HW_SEL_TYPE, true);
  pref.save(&s);
}

static ControlGrant stored_grant() {
  ControlGrant g{};
  auto pref = global_preferences->make_preference<ControlGrant>(HW_GRANT_TYPE, true);
  pref.load(&g);
  return g;
}

static bool stored_grant_valid() {
  ControlGrant g = stored_grant();
  return grant_valid(&g);
}

// 5C 00 20 6D LEN [3 pad bytes] model-bytes CHK.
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

static void hear_data(TestHW &hw) {
  std::vector<uint8_t> f = {0x5C, 0x00, 0x20, 0x68, 0x04, 0x44, 0x9C, 0x7D, 0x00};
  f.push_back(nibe::calc_crc_5c(f.data()));
  hw.on_frame_(f.data(), (uint8_t) f.size());
}

int main() {
  // 1. Pure mode/write policy: unclaimed ignores grants; only CONTROL can write.
  {
    ControlGrant g = valid_grant();
    static_assert(sizeof(ControlGrant{}) == 32, "grant NVS layout");
    assert(effective_mode(false, &g, true, true) == SecurityMode::UNCLAIMED);
    assert(effective_mode(false, nullptr, false, false) == SecurityMode::UNCLAIMED);
    assert(effective_mode(true, nullptr, true, true) == SecurityMode::CLAIMED);
    assert(effective_mode(true, &g, true, true) == SecurityMode::CONTROL);
    assert(effective_mode(true, &g, false, true) == SecurityMode::CLAIMED);
    assert(effective_mode(true, &g, true, false) == SecurityMode::CLAIMED);

    ControlGrant corrupt = g;
    corrupt.version++;
    assert(effective_mode(true, &corrupt, true, true) == SecurityMode::CLAIMED);
    corrupt = g; corrupt.protocol = 2;
    assert(effective_mode(true, &corrupt, true, true) == SecurityMode::CLAIMED);
    corrupt = g; corrupt.pending_reboot = 2;
    assert(effective_mode(true, &corrupt, true, true) == SecurityMode::CLAIMED);
    corrupt = g; corrupt.confirmed_model[0] = '\0';
    assert(effective_mode(true, &corrupt, true, true) == SecurityMode::CLAIMED);
    corrupt = g; std::memset(corrupt.confirmed_model, 'X', sizeof(corrupt.confirmed_model));
    assert(effective_mode(true, &corrupt, true, true) == SecurityMode::CLAIMED);
    corrupt = valid_grant("F750", 0, 1);
    assert(effective_mode(true, &corrupt, true, true) == SecurityMode::CLAIMED);

    assert(!can_write(SecurityMode::UNCLAIMED, true, true, 1));
    assert(!can_write(SecurityMode::CLAIMED, true, true, 1));
    assert(!can_write(SecurityMode::CONTROL, false, true, 1));
    assert(!can_write(SecurityMode::CONTROL, true, false, 1));
    assert(!can_write(SecurityMode::CONTROL, true, true, 0));
    assert(can_write(SecurityMode::CONTROL, true, true, 1));
    assert(can_write(SecurityMode::CONTROL, true, true, 3));
  }

  // 2. Unclaimed boot is read-only, clears any stale grant, and rejects picker unlock.
  {
    reset_all();
    store_grant(valid_grant());
    TestHW hw;
    hw.set_model("F750");
    hw.setup();
    assert(hw.security_profile() == SecurityProfile::UNIVERSAL);
    assert(hw.security_mode() == SecurityMode::UNCLAIMED);
    assert(std::strcmp(hw.security_mode_text(), "unclaimed") == 0);
    assert(!hw.control_enabled());
    assert(!stored_grant_valid());
    assert(!hw.register_write_allowed(47011));
    hw.set_picker_unlocked(true);
    assert(!hw.picker_unlocked());
    hw.queue_write(47011, 5);
    assert(hw.writes_.empty());
  }

  // 3. Claimed with missing or corrupt grant stays CLAIMED and clears corruption.
  {
    reset_all();
    TestHW missing;
    missing.set_api_provisioned_for_test(true);
    missing.set_model("F750");
    missing.setup();
    assert(missing.security_mode() == SecurityMode::CLAIMED);
    assert(std::strcmp(missing.security_mode_text(), "claimed") == 0);
    assert(!missing.control_enabled());
    missing.queue_write(47011, 5);
    assert(missing.writes_.empty());

    ControlGrant corrupt = valid_grant();
    corrupt.version = 99;
    store_grant(corrupt);
    TestHW broken;
    broken.set_api_provisioned_for_test(true);
    broken.set_model("F750");
    broken.setup();
    assert(broken.security_mode() == SecurityMode::CLAIMED);
    assert(!stored_grant_valid());
    broken.queue_write(47011, 5);
    assert(broken.writes_.empty());
  }

  // 4. A matching claimed grant enables CONTROL; model/protocol mismatch clears it.
  {
    reset_all();
    store_grant(valid_grant());
    TestHW matching;
    matching.set_api_provisioned_for_test(true);
    matching.set_model("F750");
    matching.setup();
    assert(matching.security_mode() == SecurityMode::CONTROL);
    assert(std::strcmp(matching.security_mode_text(), "control") == 0);
    assert(matching.control_enabled());

    reset_all();
    store_grant(valid_grant());
    TestHW autodetect;
    autodetect.set_api_provisioned_for_test(true);
    autodetect.setup();
    assert(autodetect.security_mode() == SecurityMode::CLAIMED);  // unknown fails closed
    assert(stored_grant_valid());  // but OTA/autodetect may still confirm this model
    hear_model(autodetect, "F750");
    assert(autodetect.security_mode() == SecurityMode::CONTROL);

    reset_all();
    store_grant(valid_grant());
    TestHW changed_before_reboot;
    changed_before_reboot.set_api_provisioned_for_test(true);
    changed_before_reboot.setup();
    assert(stored_grant_valid());
    hear_model(changed_before_reboot, "F1345");
    assert(changed_before_reboot.active_model()->meta_idx == HW_MODEL_F1345);
    assert(!stored_grant_valid());
    assert(changed_before_reboot.security_mode() == SecurityMode::CLAIMED);
    assert(!changed_before_reboot.model_reboot_required());

    reset_all();
    store_grant(valid_grant());
    TestHW wrong_model;
    wrong_model.set_api_provisioned_for_test(true);
    wrong_model.set_model("F1345");
    wrong_model.setup();
    assert(!stored_grant_valid());  // known boot-time mismatch is cleared immediately
    assert(wrong_model.security_mode() == SecurityMode::CLAIMED);
    assert(!stored_grant_valid());
    assert(wrong_model.activate_model_("F750"));
    assert(wrong_model.security_mode() == SecurityMode::CLAIMED);  // grant was cleared, not repaired

    reset_all();
    store_grant(valid_grant("F750", 1));
    TestHW wrong_protocol;
    wrong_protocol.set_api_provisioned_for_test(true);
    wrong_protocol.set_model("F750");
    wrong_protocol.setup();
    assert(!stored_grant_valid());  // known boot-time protocol mismatch is cleared immediately
    assert(wrong_protocol.security_mode() == SecurityMode::CLAIMED);
    assert(!stored_grant_valid());
  }

  // 4b. Alarm reset is explicit, CONTROL+native NIBE only, and stale-bus aware;
  //     HA button works with picker locked, HTTP endpoint requires picker unlocked.
  {
    reset_all();
    TestHW unclaimed;
    unclaimed.set_model("F750");
    unclaimed.setup();
    assert(!unclaimed.request_alarm_reset());
    assert(unclaimed.writes_.empty());
    assert(App.buttons.empty());
    TestPicker unclaimed_picker(&unclaimed);
    assert(unclaimed_picker.post("/heatwhisper/reset_alarm", {}) == 403);

    reset_all();
    TestHW claimed;
    claimed.set_api_provisioned_for_test(true);
    claimed.set_picker_unlocked(true);
    claimed.set_model("F750");
    claimed.setup();
    assert(!claimed.request_alarm_reset());
    assert(claimed.writes_.empty());
    assert(App.buttons.empty());
    TestPicker claimed_picker(&claimed);
    assert(claimed_picker.post("/heatwhisper/reset_alarm", {}) == 403);

    reset_all();
    store_grant(valid_grant());
    TestHW control;
    control.set_api_provisioned_for_test(true);
    control.set_model("F750");
    control.setup();
    assert(control.security_mode() == SecurityMode::CONTROL);
    assert(App.buttons.size() == 1);
    assert(!control.request_alarm_reset());  // no fresh pump response yet
    hear_data(control);
    assert(control.request_alarm_reset());
    assert(control.writes_.size() == 1);
    assert(control.writes_.front().addr == 45171 && control.writes_.front().raw == 1);
    control.writes_.pop_sent();

    assert(!control.picker_unlocked());
    App.buttons.front()->press();  // HA button works even when picker is locked
    assert(control.writes_.size() == 1);
    assert(control.writes_.front().addr == 45171 && control.writes_.front().raw == 1);
    control.writes_.pop_sent();

    TestPicker picker(&control);
    assert(picker.post("/heatwhisper/reset_alarm", {}) == 403);  // HTTP endpoint requires unlock
    control.set_picker_unlocked(true);
    assert(picker.post("/heatwhisper/reset_alarm", {}) == 200);
    assert(picker.last_body_ == "alarm reset queued");
    assert(picker.post("/heatwhisper/reset_alarm", {}) == 200);
    assert(control.writes_.size() == 2);  // one-shot resets bypass dedupe

    // 4b2. Queue rejection (all four slots are safeguard restorations) is
    // truthful for both the direct method and HTTP endpoint; queue unchanged.
    {
      while (!control.writes_.empty()) control.writes_.pop_sent();
      const uint16_t restore_addrs[4] = {47041, 47370, 47371, 47387};
      for (uint16_t addr : restore_addrs)
        assert(control.writes_.enqueue(addr, 1, true, false, WriteSource::SAFEGUARD_RESTORE)
               == QueueResult::ENQUEUED);
      assert(control.writes_.size() == 4);
      assert(!control.request_alarm_reset());
      assert(control.writes_.size() == 4);
      assert(picker.post("/heatwhisper/reset_alarm", {}) == 409);
      assert(picker.last_body_.find("full") != std::string::npos ||
             picker.last_body_.find("queue") != std::string::npos);
      assert(picker.last_body_ != "alarm reset queued");
      assert(control.writes_.size() == 4);
      for (uint16_t addr : restore_addrs) {
        assert(control.writes_.front().addr == addr);
        assert(control.writes_.front().raw == 1);
        assert(control.writes_.front().source == WriteSource::SAFEGUARD_RESTORE);
        control.writes_.pop_failed();
      }
      assert(control.writes_.empty());
    }

    control.revoke_control_grant();
    assert(!control.request_alarm_reset());
    App.buttons.front()->press();
    assert(control.writes_.empty());

    reset_all();
    store_grant(valid_grant("F750", 1));
    TestHW legacy_protocol;
    legacy_protocol.set_api_provisioned_for_test(true);
    legacy_protocol.set_model("F750");
    legacy_protocol.setup();
    assert(legacy_protocol.security_mode() == SecurityMode::CLAIMED);
    assert(!stored_grant_valid());
    assert(!legacy_protocol.request_alarm_reset());
    assert(legacy_protocol.writes_.empty());
    assert(App.buttons.empty());

    reset_all();
    store_grant(valid_grant());
    TestHW autodetect;
    autodetect.set_api_provisioned_for_test(true);
    autodetect.setup();
    assert(App.buttons.empty());
    hear_model(autodetect, "F750");
    assert(autodetect.security_mode() == SecurityMode::CONTROL);
    assert(App.buttons.empty());  // metadata activated, but model-specific entities wait for reboot
    TestHW rebooted;
    rebooted.set_api_provisioned_for_test(true);
    rebooted.set_model("F750");
    rebooted.setup();
    assert(rebooted.security_mode() == SecurityMode::CONTROL);
    assert(App.buttons.size() == 1);
  }

  // 4c. Defaults stay read-only outside CONTROL; even CONTROL defaults keep
  //     43005 as a sensor unless a v2 saved selection explicitly opts in.
  {
    reset_all();
    TestHW unclaimed;
    unclaimed.set_model("F750");
    unclaimed.setup();
    assert(App.sensors.size() == HW_DEFAULTS_N);
    assert(App.numbers.empty() && non_system_switches() == 0 && App.selects.empty());
    assert(std::find(App.switches.begin(), App.switches.end(), "Unlock Register Picker") != App.switches.end());

    reset_all();
    HeatWhisperSelection saved_default{};
    saved_default.version = 2;
    saved_default.count = 1;
    saved_default.addrs[0] = 47011;
    store_selection(saved_default);
    TestHW claimed;
    claimed.set_api_provisioned_for_test(true);
    claimed.set_model("F750");
    claimed.setup();
    assert(App.sensors.size() == 1);
    assert(App.sensors.front() == "Heat Offset S1");
    assert(App.numbers.empty() && non_system_switches() == 0 && App.selects.empty());

    reset_all();
    store_grant(valid_grant());
    TestHW control;
    control.set_api_provisioned_for_test(true);
    control.set_model("F750");
    control.setup();
    assert(App.sensors.size() == HW_DEFAULTS_N);
    assert(App.numbers.empty() && non_system_switches() == 0 && App.selects.empty());
    TestPicker picker(&control);
    std::string j = picker.list_json();
    assert(json_row(j, "\"a\":43005").find("\"ro\":1") != std::string::npos);
    assert(json_row(j, "\"a\":47011").find("\"ro\":1") != std::string::npos);
    assert(json_row(j, "\"a\":47004").find("\"ro\":1") == std::string::npos);

    reset_all();
    HeatWhisperSelection explicit_controls{};
    explicit_controls.version = 2;
    explicit_controls.count = 4;
    explicit_controls.addrs[0] = 47011;
    explicit_controls.addrs[1] = 43005;
    explicit_controls.addrs[2] = 40004;
    explicit_controls.addrs[3] = 47041;
    store_selection(explicit_controls);
    store_grant(valid_grant());
    TestHW opted_in;
    opted_in.set_api_provisioned_for_test(true);
    opted_in.set_model("F750");
    opted_in.setup();
    assert(App.numbers.size() == 2);
    assert(std::find(App.numbers.begin(), App.numbers.end(), "Heat Offset S1") != App.numbers.end());
    assert(std::find(App.numbers.begin(), App.numbers.end(), "Degree Minutes") != App.numbers.end());
    assert(App.selects.size() == 1 && App.selects.front() == "Hot Water Comfort Mode");
    assert(App.sensors.size() == 1 && App.sensors.front() == "BT1 Outdoor");

    reset_all();
    HeatWhisperSelectionV1 legacy{};
    legacy.version = 1;
    legacy.count = 1;
    legacy.addrs[0] = 43005;
    store_selection_v1(legacy);
    store_grant(valid_grant());
    TestHW migrated;
    migrated.set_api_provisioned_for_test(true);
    migrated.set_model("F750");
    migrated.setup();
    assert(App.sensors.size() == 1 && App.sensors.front() == "Degree Minutes");
    assert(App.numbers.empty());
  }

  // 4d. Saved selections keep valid rows and compact their read-only bits;
  //     addresses absent from the active model are skipped on load.
  {
    reset_all();
    HeatWhisperSelection saved{};
    saved.version = 2;
    saved.count = 4;
    saved.addrs[0] = 49999;
    saved.addrs[1] = 40004;
    saved.addrs[2] = 40008;  // absent from F1345
    saved.addrs[3] = 47011;
    saved.set_ro(3, true);
    store_selection(saved);
    store_grant(valid_grant("F1345"));
    TestHW hw;
    hw.set_api_provisioned_for_test(true);
    hw.set_model("F1345");
    hw.setup();
    assert(App.sensors.size() == 2);
    assert(std::find(App.sensors.begin(), App.sensors.end(), "BT1 Outdoor") != App.sensors.end());
    assert(std::find(App.sensors.begin(), App.sensors.end(), "Heat Offset S1") != App.sensors.end());
    assert(App.numbers.empty() && non_system_switches() == 0 && App.selects.empty());
    HeatWhisperSelection loaded{};
    assert(hw.load_selection(&loaded));
    assert(loaded.count == 2);
    assert(loaded.addrs[0] == 40004 && loaded.addrs[1] == 47011);
    assert(loaded.is_ro(1));
  }

  // 5. A changed 0x6D announcement invalidates CONTROL immediately.
  {
    reset_all();
    store_grant(valid_grant());
    TestHW hw;
    hw.set_api_provisioned_for_test(true);
    hw.set_model("F750");
    hw.setup();
    assert(hw.security_mode() == SecurityMode::CONTROL);
    hear_model(hw, "F1345");
    assert(hw.model_reboot_required());
    assert(hw.security_mode() == SecurityMode::CLAIMED);
    assert(!stored_grant_valid());
    assert(!hw.enable_control("F750", 0, HW_FW_VERSION));  // stale active model is not confirmable
  }

  // 6. CONTROL rejects stale bus, unknown/fallback, and read-only addresses;
  //    it accepts only a writable active-model row after pump communication.
  {
    reset_all();
    store_grant(valid_grant());
    TestHW hw;
    hw.set_api_provisioned_for_test(true);
    hw.set_model("F750");
    hw.setup();
    assert(hw.security_mode() == SecurityMode::CONTROL);
    assert(!hw.bus_healthy());
    assert(!hw.register_write_allowed(47011));
    hw.queue_write(47011, 5);
    assert(hw.writes_.empty());

    hear_data(hw);
    assert(hw.bus_healthy());
    assert(hw.register_write_allowed(47011));
    assert(!hw.register_write_allowed(40004));  // read-only sensor
    assert(!hw.register_write_allowed(40018));  // read-only in F750
    assert(!hw.register_write_allowed(49999));  // absent from active model
    assert(!hw.register_write_allowed(10001));  // wire-level read-only range
    hw.queue_write(47011, 5);
    assert(hw.writes_.size() == 1 && hw.writes_.front().addr == 47011);
    hw.writes_.pop_sent();

    stub_millis = 119999;
    assert(hw.bus_healthy());  // NIBE timeout is 120000 ms
    stub_millis = 120000;
    assert(!hw.bus_healthy());  // age at the timeout is stale
    assert(!hw.register_write_allowed(47011));
    hw.queue_write(47011, 9);
    assert(hw.writes_.empty());

    assert(!hw.activate_model_("NoSuchModel"));
    assert(!hw.model_known());
    assert(hw.security_mode() == SecurityMode::CLAIMED);
    assert(!hw.register_write_allowed(40004));  // fallback rows are read-only
  }

  // 7. Same address is authorized only under its confirmed model/protocol.
  {
    reset_all();
    store_grant(valid_grant("F1345"));
    TestHW f1345;
    f1345.set_api_provisioned_for_test(true);
    f1345.set_model("F1345");
    f1345.setup();
    hear_data(f1345);
    assert(f1345.register_write_allowed(47011));
    assert(f1345.meta_for(47011)->rw == 1);
  }

  // 8. enable_control validates active model, protocol, and exact firmware;
  //    pending_reboot persists, blocks writes, and clears only on the next boot.
  {
    reset_all();
    TestHW hw;
    hw.set_api_provisioned_for_test(true);
    hw.set_model("F750");
    hw.setup();
    assert(!hw.enable_control("NoSuchModel", 0, HW_FW_VERSION));
    assert(!hw.enable_control("F1255", 0, HW_FW_VERSION));  // known, but not the active model
    assert(!hw.enable_control("F750", 0, "wrong-firmware"));
    assert(!hw.enable_control("F750", 0, ""));
    assert(!hw.enable_control("F750", 1, HW_FW_VERSION));
    assert(!hw.enable_control("F750", 2, HW_FW_VERSION));
    assert(hw.enable_control("F750", 0, HW_FW_VERSION));

    ControlGrant saved = stored_grant();
    assert(saved.version == kControlGrantVersion);
    assert(saved.protocol == 0 && saved.pending_reboot == 1);
    assert(std::strcmp(saved.confirmed_model, "F750") == 0);
    assert(hw.security_mode() == SecurityMode::CLAIMED);
    assert(hw.control_pending_reboot());
    assert(!hw.control_enabled());
    hear_model(hw, "F750");
    assert(!hw.register_write_allowed(47011));
    hw.queue_write(47011, 5);
    assert(hw.writes_.empty());
    assert(stored_grant().pending_reboot == 1);  // checking mode must not consume the grant

    TestHW rebooted;
    rebooted.set_api_provisioned_for_test(true);
    rebooted.set_model("F750");
    rebooted.setup();
    assert(stored_grant().pending_reboot == 0);
    assert(rebooted.security_mode() == SecurityMode::CONTROL);
    hear_data(rebooted);
    assert(rebooted.register_write_allowed(47011));
    rebooted.queue_write(47011, 5);
    assert(rebooted.writes_.size() == 1);

    TestHW unclaimed;
    assert(!unclaimed.enable_control("F750", 0, HW_FW_VERSION));
    stub_pref_store().erase(HW_MODE_TYPE);  // isolate autodetection from the prior saved model
    TestHW unknown;
    unknown.set_api_provisioned_for_test(true);
    unknown.setup();
    assert(!unknown.enable_control("F750", 0, HW_FW_VERSION));
  }

  // 8b. Re-enabling or disabling control revokes queued writes immediately.
  {
    reset_all();
    store_grant(valid_grant());
    TestHW hw;
    hw.set_api_provisioned_for_test(true);
    hw.set_model("F750");
    hw.setup();
    hear_data(hw);
    hw.queue_write(47011, 5);
    assert(hw.writes_.size() == 1);

    assert(hw.enable_control("F750", 0, HW_FW_VERSION));
    assert(stored_grant().pending_reboot == 1);
    assert(hw.security_mode() == SecurityMode::CLAIMED);
    assert(hw.writes_.empty());  // the pending-reboot grant revokes queued writes
    hw.queue_write(47011, 9);
    assert(hw.writes_.empty());

    reset_all();
    store_grant(valid_grant());
    TestHW disable_hw;
    disable_hw.set_api_provisioned_for_test(true);
    disable_hw.set_model("F750");
    disable_hw.setup();
    hear_data(disable_hw);
    disable_hw.queue_write(47011, 5);
    assert(disable_hw.writes_.size() == 1);
    assert(disable_hw.disable_control());
    assert(!stored_grant_valid());
    assert(disable_hw.security_mode() == SecurityMode::CLAIMED);
    assert(disable_hw.writes_.empty());
  }

  // 9. Picker unlock timeout auto-relocks safely across millis() rollover;
  //    control/enable and control/disable require claimed + unlocked device.
  {
    reset_all();
    TestHW unclaimed;
    unclaimed.set_model("F750");
    unclaimed.setup();
    TestPicker unclaimed_picker(&unclaimed);
    assert(unclaimed_picker.post("/heatwhisper/control/enable",
                                 {{"model", "F750"}, {"protocol", "0"},
                                  {"firmware", HW_FW_VERSION}}) == 403);
    assert(unclaimed_picker.post("/heatwhisper/control/disable", {}) == 403);
    assert(!stored_grant_valid());

    reset_all();
    stub_millis = UINT32_MAX - 100;
    TestHW lock_test;
    lock_test.set_api_provisioned_for_test(true);
    lock_test.set_model("F750");
    lock_test.setup();
    lock_test.set_picker_unlocked(true);
    assert(lock_test.picker_unlocked());
    stub_millis = (UINT32_MAX - 100) + kPickerUnlockTimeoutMs - 1;
    lock_test.loop();
    assert(lock_test.picker_unlocked());
    stub_millis = (UINT32_MAX - 100) + kPickerUnlockTimeoutMs;
    lock_test.loop();
    assert(!lock_test.picker_unlocked());

    reset_all();
    TestHW unknown;
    unknown.set_api_provisioned_for_test(true);
    unknown.set_picker_unlocked(true);
    unknown.setup();
    TestPicker unknown_picker(&unknown);
    assert(unknown_picker.post("/heatwhisper/control/enable",
                               {{"model", "F750"}, {"protocol", "0"},
                                {"firmware", HW_FW_VERSION}}) == 409);

    reset_all();
    TestHW claimed;
    claimed.set_api_provisioned_for_test(true);
    claimed.set_model("F750");
    claimed.setup();
    TestPicker picker(&claimed);
    picker.handler.setup();
    assert(picker.base.authenticated_handlers == 1);
    assert(picker.base.unauthenticated_handlers == 0);
    std::string locked_json = picker.list_json();
    assert(locked_json.find("\"security_mode\":\"claimed\"") != std::string::npos);
    assert(locked_json.find("\"picker_unlocked\":0") != std::string::npos);
    assert(picker.post("/heatwhisper/control/enable",
                       {{"model", "F750"}, {"protocol", "0"},
                        {"firmware", HW_FW_VERSION}}) == 403);

    claimed.set_picker_unlocked(true);
    std::string unlocked_json = picker.list_json();
    assert(unlocked_json.find("\"picker_unlocked\":1") != std::string::npos);
    AsyncWebServerRequest route;
    route.method_ = HTTP_POST;
    route.url_ = "/heatwhisper/control/enable";
    assert(picker.handler.canHandle(&route));
    route.url_ = "/heatwhisper/control/disable";
    assert(picker.handler.canHandle(&route));
    route.method_ = HTTP_GET;
    assert(!picker.handler.canHandle(&route));
    assert(picker.post("/heatwhisper/control/enable",
                       {{"model", "F1255"}, {"protocol", "0"},
                        {"firmware", HW_FW_VERSION}}) == 400);
    assert(picker.post("/heatwhisper/control/enable",
                       {{"model", "F750"}, {"protocol", "1"},
                        {"firmware", HW_FW_VERSION}}) == 400);
    assert(picker.post("/heatwhisper/control/enable",
                       {{"model", "F750"}, {"protocol", "2"},
                        {"firmware", HW_FW_VERSION}}) == 400);
    assert(picker.post("/heatwhisper/control/enable",
                       {{"model", "F750"}, {"protocol", "0"},
                        {"firmware", "wrong-firmware"}}) == 400);
    assert(picker.post("/heatwhisper/control/enable",
                       {{"model", "F750"}, {"protocol", "0"},
                        {"firmware", ""}}) == 400);
    assert(!stored_grant_valid());
    int before_sync = stub_preferences.sync_count;
    assert(picker.post("/heatwhisper/control/enable",
                       {{"model", "F750"}, {"protocol", "0"},
                        {"firmware", HW_FW_VERSION}}) == 200);
    assert(stub_preferences.sync_count > before_sync);
    assert(picker.last_body_ == "saved,reboot");
    std::string pending_json = picker.list_json();
    assert(pending_json.find("\"control_pending_reboot\":1") != std::string::npos);
    ControlGrant pending = stored_grant();
    assert(pending.pending_reboot == 1 && pending.protocol == 0);
    assert(std::strcmp(pending.confirmed_model, "F750") == 0);
    assert(claimed.security_mode() == SecurityMode::CLAIMED);
    before_sync = stub_preferences.sync_count;
    assert(picker.post("/heatwhisper/control/disable", {}) == 200);
    assert(stub_preferences.sync_count > before_sync);
    assert(picker.last_body_ == "disabled,reboot");
    assert(!stored_grant_valid());
  }

  // 10. Non-NIBE mode POSTs are rejected; legacy mode!=0 NVS records fall back to NIBE;
  //     a saved model change revokes the grant and queued writes immediately.
  {
    reset_all();
    store_grant(valid_grant());
    HeatWhisperMode legacy_mode{};
    legacy_mode.version = 1;
    legacy_mode.mode = 1;
    std::strncpy(legacy_mode.model, "F750", sizeof(legacy_mode.model) - 1);
    global_preferences->make_preference<HeatWhisperMode>(HW_MODE_TYPE, true).save(&legacy_mode);
    TestHW legacy;
    legacy.set_api_provisioned_for_test(true);
    legacy.setup();
    assert(legacy.get_model().empty());  // legacy mode=1 did not restore modbus pin
    assert(legacy.security_mode() == SecurityMode::CLAIMED);

    reset_all();
    store_grant(valid_grant());
    TestHW hw;
    hw.set_api_provisioned_for_test(true);
    hw.set_picker_unlocked(true);
    hw.set_experimental_models(true);
    hw.set_model("F750");
    hw.setup();
    hear_data(hw);
    hw.queue_write(47011, 5);
    assert(hw.writes_.size() == 1);
    TestPicker picker(&hw);
    assert(picker.post("/heatwhisper/registers/mode",
                       {{"mode", "modbus"}, {"model", "F750"}}) == 400);
    assert(stored_grant_valid());
    assert(hw.writes_.size() == 1);

    assert(picker.post("/heatwhisper/registers/mode",
                       {{"mode", "nibe"}, {"model", "F1255"}}) == 200);
    assert(!stored_grant_valid());
    assert(hw.security_mode() == SecurityMode::CLAIMED);
    assert(hw.writes_.empty());
  }

  // 11. Picker mutation is device-gated: unclaimed/locked denied; unknown model 409;
  //     claimed+unlocked selection still validates every address against active metadata.
  {
    reset_all();
    TestHW unclaimed;
    unclaimed.set_model("F750");
    unclaimed.setup();
    TestPicker unclaimed_picker(&unclaimed);
    assert(unclaimed_picker.post("/heatwhisper/registers/save", {{"addrs", "40004"}}) == 403);
    assert(unclaimed_picker.post("/heatwhisper/registers/mode", {{"mode", "nibe"}}) == 403);

    reset_all();
    TestHW locked;
    locked.set_api_provisioned_for_test(true);
    locked.set_model("F750");
    locked.setup();
    TestPicker locked_picker(&locked);
    assert(locked_picker.post("/heatwhisper/registers/save", {{"addrs", "40004"}}) == 403);
    assert(locked_picker.post("/heatwhisper/registers/mode", {{"mode", "nibe"}}) == 403);

    reset_all();
    HeatWhisperSelection non_fallback{};
    non_fallback.version = 2;
    non_fallback.count = 1;
    non_fallback.addrs[0] = 47011;
    store_selection(non_fallback);
    TestHW unknown;
    unknown.set_api_provisioned_for_test(true);
    unknown.set_picker_unlocked(true);
    unknown.setup();
    assert(App.sensors.size() == 10);  // saved model-specific rows cannot suppress fallback discovery
    assert(App.numbers.empty() && non_system_switches() == 0 && App.selects.empty());
    TestPicker unknown_picker(&unknown);
    assert(unknown_picker.post("/heatwhisper/registers/save", {{"addrs", "40004"}}) == 409);
    assert(unknown_picker.post("/heatwhisper/registers/mode", {{"mode", "nibe"}, {"model", "F750"}}) == 409);

    reset_all();
    TestHW claimed;
    claimed.set_api_provisioned_for_test(true);
    claimed.set_picker_unlocked(true);
    claimed.set_model("F750");
    claimed.setup();
    TestPicker picker(&claimed);
    int save_sync_before = stub_preferences.sync_count;
    assert(picker.post("/heatwhisper/registers/save", {{"addrs", "40004,47011,47041"}}) == 200);
    assert(stub_preferences.sync_count > save_sync_before);
    assert(picker.post("/heatwhisper/registers/save", {{"addrs", "49999"}}) == 400);
    assert(picker.post("/heatwhisper/registers/save", {{"addrs", "40004:bad"}}) == 400);

    // CLAIMED save must force ro=1 on tier>0 rows in NVS so enabling CONTROL later
    // never silently turns them into writable number/select entities.
    assert(picker.post("/heatwhisper/control/enable",
                       {{"model", "F750"}, {"protocol", "0"},
                        {"firmware", HW_FW_VERSION}}) == 200);
    App.sensors.clear(); App.numbers.clear(); App.switches.clear(); App.selects.clear(); App.buttons.clear();
    TestHW rebooted;
    rebooted.set_api_provisioned_for_test(true);
    rebooted.set_model("F750");
    rebooted.setup();
    assert(rebooted.security_mode() == SecurityMode::CONTROL);
    assert(App.sensors.size() == 3);
    assert(App.numbers.empty() && non_system_switches() == 0 && App.selects.empty());
  }

  // 12. Port-80 CSRF protection on all mutating picker POST routes.
  {
    reset_all();
    store_grant(valid_grant());
    TestHW hw;
    hw.set_api_provisioned_for_test(true);
    hw.set_picker_unlocked(true);
    hw.set_model("F750");
    hw.setup();
    hear_data(hw);
    TestPicker picker(&hw);

    // Missing custom header -> 403 on all 5 routes
    assert(picker.post_headers("/heatwhisper/registers/save", {{"addrs", "40004"}}, {}) == 403);
    assert(picker.post_headers("/heatwhisper/registers/mode", {{"mode", "nibe"}}, {}) == 403);
    assert(picker.post_headers("/heatwhisper/control/enable",
                               {{"model", "F750"}, {"protocol", "0"}, {"firmware", HW_FW_VERSION}}, {}) == 403);
    assert(picker.post_headers("/heatwhisper/control/disable", {}, {}) == 403);
    assert(picker.post_headers("/heatwhisper/reset_alarm", {}, {}) == 403);
    assert(hw.writes_.empty());

    // Wrong custom header value -> 403
    assert(picker.post_headers("/heatwhisper/registers/save", {{"addrs", "40004"}},
                               {{"X-HeatWhisper-Request", "0"}}) == 403);

    // Cross-origin Origin -> 403
    assert(picker.post_headers("/heatwhisper/registers/save", {{"addrs", "40004"}},
                               {{"X-HeatWhisper-Request", "1"},
                                {"Origin", "http://evil.example"},
                                {"Host", "heat-whisper.local"}}) == 403);

    // Origin: null -> 403
    assert(picker.post_headers("/heatwhisper/control/disable", {},
                               {{"X-HeatWhisper-Request", "1"},
                                {"Origin", "null"},
                                {"Host", "heat-whisper.local"}}) == 403);

    // Origin without Host -> 403
    assert(picker.post_headers("/heatwhisper/reset_alarm", {},
                               {{"X-HeatWhisper-Request", "1"},
                                {"Origin", "http://heat-whisper.local"}}) == 403);

    // Sec-Fetch-Site cross-site / same-site -> 403
    assert(picker.post_headers("/heatwhisper/registers/save", {{"addrs", "40004"}},
                               {{"X-HeatWhisper-Request", "1"},
                                {"Sec-Fetch-Site", "cross-site"}}) == 403);
    assert(picker.post_headers("/heatwhisper/registers/save", {{"addrs", "40004"}},
                               {{"X-HeatWhisper-Request", "1"},
                                {"Sec-Fetch-Site", "same-site"}}) == 403);

    // Valid same-origin + case-insensitive / :80 normalization -> 200
    assert(picker.post_headers("/heatwhisper/reset_alarm", {},
                               {{"X-HeatWhisper-Request", "1"},
                                {"Origin", "http://heat-whisper.local"},
                                {"Host", "heat-whisper.local"},
                                {"Sec-Fetch-Site", "same-origin"}}) == 200);
    assert(picker.post_headers("/heatwhisper/registers/save", {{"addrs", "40004"}},
                               {{"X-HeatWhisper-Request", "1"},
                                {"Origin", "http://HEAT-WHISPER.LOCAL:80"},
                                {"Host", "heat-whisper.local"},
                                {"Sec-Fetch-Site", "same-origin"}}) == 200);
    assert(picker.post_headers("/heatwhisper/control/enable",
                               {{"model", "F750"}, {"protocol", "0"}, {"firmware", HW_FW_VERSION}},
                               {{"X-HeatWhisper-Request", "1"},
                                {"Origin", "http://heat-whisper.local"},
                                {"Host", "heat-whisper.local"}}) == 200);
    assert(picker.post_headers("/heatwhisper/control/disable", {},
                               {{"X-HeatWhisper-Request", "1"},
                                {"Origin", "http://heat-whisper.local"},
                                {"Host", "heat-whisper.local"}}) == 200);
    assert(picker.post_headers("/heatwhisper/registers/mode", {{"mode", "nibe"}},
                               {{"X-HeatWhisper-Request", "1"},
                                {"Origin", "http://heat-whisper.local"},
                                {"Host", "heat-whisper.local"}}) == 200);
  }

  // 14. Atomic 1-reboot "Enable Control + Smart Optimizer Preset" (preset=optimizer)
  {
    reset_all();
    TestHW hw;
    hw.set_api_provisioned_for_test(true);
    hw.set_picker_unlocked(true);
    hw.set_model("F750");
    hw.setup();
    TestPicker picker(&hw);

    // Unknown preset fails closed with 400 and persists nothing.
    assert(picker.post("/heatwhisper/control/enable",
                       {{"model", "F750"}, {"protocol", "0"}, {"firmware", HW_FW_VERSION},
                        {"preset", "bogus"}}) == 400);
    assert(!stored_grant_valid());
    assert(!hw.control_pending_reboot());

    // Atomic preset=optimizer saves both ControlGrant(pending_reboot=1) and v2 selection,
    // staying CLAIMED (writes blocked) until reboot.
    assert(picker.post("/heatwhisper/control/enable",
                       {{"model", "F750"}, {"protocol", "0"}, {"firmware", HW_FW_VERSION},
                        {"preset", "optimizer"}}) == 200);
    assert(hw.security_mode() == SecurityMode::CLAIMED);
    assert(hw.control_pending_reboot());
    assert(!hw.register_write_allowed(47011));

    // One simulated reboot boots directly into CONTROL with writable optimizer entities
    // and keeps Degree Minutes (43005) read-only as a sensor.
    App.sensors.clear(); App.numbers.clear(); App.switches.clear(); App.selects.clear(); App.buttons.clear();
    TestHW rebooted;
    rebooted.set_api_provisioned_for_test(true);
    rebooted.set_model("F750");
    rebooted.setup();
    assert(rebooted.security_mode() == SecurityMode::CONTROL);
    assert(!rebooted.control_pending_reboot());
    assert(std::find(App.numbers.begin(), App.numbers.end(), "Heat Offset S1") != App.numbers.end());
    assert(std::find(App.selects.begin(), App.selects.end(), "Hot Water Comfort Mode") != App.selects.end());
    assert(std::find(App.selects.begin(), App.selects.end(), "Temporary Lux") != App.selects.end());
    assert(std::find(App.switches.begin(), App.switches.end(), "Allow Additive Heating") != App.switches.end());
    assert(std::find(App.switches.begin(), App.switches.end(), "Allow Heating") != App.switches.end());
    assert(std::find(App.switches.begin(), App.switches.end(), "Hot Water Production") != App.switches.end());
    assert(std::find(App.sensors.begin(), App.sensors.end(), "Degree Minutes") != App.sensors.end());
    assert(std::find(App.numbers.begin(), App.numbers.end(), "Degree Minutes") == App.numbers.end());

    // 15. Physical 10s BOOT-button factory_reset_pairing() revokes grant, de-provisions & reboots
    int syncs_before = stub_preferences.sync_count;
    int reboots_before = App.reboot_count;
    rebooted.factory_reset_pairing();
    assert(!stored_grant_valid());
    assert(!rebooted.api_provisioned());
    assert(rebooted.security_mode() == SecurityMode::UNCLAIMED);
    assert(stub_preferences.sync_count > syncs_before);
    assert(App.reboot_count == reboots_before + 1);
  }

  printf("control grant harness ok\n");
  return 0;
}
"""


def _compile_and_run():
    assert os.path.exists(GRANT_H), "components/heatwhisper/control_grant.h missing"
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
            ["g++", "-std=c++17", "-Wall", "-Werror", "-DUSE_NETWORK",
             src, *COMPONENT_CPP_PATHS, "-o", exe, f"-I{td}", f"-I{COMP}"],
            capture_output=True, text=True)
        assert proc.returncode == 0, f"compile failed:\n{proc.stderr}"
        proc = subprocess.run([exe], capture_output=True, text=True)
        assert proc.returncode == 0, f"harness failed:\n{proc.stdout}\n{proc.stderr}"
        assert "control grant harness ok" in proc.stdout


def test_experimental_model_gate():
    from components.heatwhisper.registers import generate_catalog_header
    models = {
        "F750": [
            {"register": "40004", "factor": 10, "size": "s16", "mode": "R",
             "titel": "BT1 Outdoor", "unit": "°C", "min": "-500", "max": "500"},
        ],
        "SMO40": [
            {"register": "40004", "factor": 10, "size": "s16", "mode": "R",
             "titel": "BT1 Outdoor", "unit": "°C", "min": "-500", "max": "500"},
            {"register": "47011", "factor": 1, "size": "s8", "mode": "R/W",
             "titel": "Heat Offset S1", "unit": "", "min": "-10", "max": "10"},
        ],
    }
    cat = generate_catalog_header(models, {})
    stubs = dict(STUBS)
    stubs["esphome/components/uart/uart.h"] = """\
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
    stubs["catalog.h"] = cat
    exp_harness = r"""
#include "heatwhisper.h"
#include "picker.h"
#include <cassert>
#include <cstdio>
#include <cstring>

using namespace esphome;
using namespace esphome::heatwhisper;

struct TestHW : HeatWhisperComponent {
  using HeatWhisperComponent::record_bus_success_;
  using HeatWhisperComponent::writes_;
};

struct TestPicker {
  web_server_base::WebServerBase base;
  HeatWhisperPickerHandler handler;
  explicit TestPicker(HeatWhisperComponent *p) : handler(&base, p) {}
  int post(const char *path, const std::map<std::string, std::string> &args) {
    AsyncWebServerRequest req;
    req.method_ = HTTP_POST;
    req.url_ = path;
    req.args_ = args;
    req.headers_["X-HeatWhisper-Request"] = "1";
    handler.handleRequest(&req);
    return req.last_code_;
  }
  std::string list_json() {
    AsyncWebServerRequest req;
    req.url_ = "/heatwhisper/registers";
    req.args_["format"] = "json";
    handler.handleRequest(&req);
    return req.last_body_;
  }
};

int main() {
  ControlGrant g{};
  g.version = kControlGrantVersion;
  g.protocol = 0;
  std::strncpy(g.confirmed_model, "SMO40", sizeof(g.confirmed_model) - 1);
  auto pref = global_preferences->make_preference<ControlGrant>(HW_GRANT_TYPE, true);
  pref.save(&g);

  TestHW locked_exp;
  locked_exp.set_api_provisioned_for_test(true);
  locked_exp.set_picker_unlocked(true);
  locked_exp.set_model("SMO40");
  locked_exp.setup();
  locked_exp.record_bus_success_();
  assert(!locked_exp.model_is_stable());
  assert(!locked_exp.register_write_allowed(47011));  // unstable model blocked without experimental_models
  locked_exp.queue_write(47011, 2);
  assert(locked_exp.writes_.empty());

  TestPicker p1(&locked_exp);
  std::string j1 = p1.list_json();
  assert(j1.find("\"experimental_models\":0") != std::string::npos);
  assert(j1.find("{\"m\":\"SMO40\"") == std::string::npos);
  assert(j1.find("\"modbus_models\"") == std::string::npos);
  assert(p1.post("/heatwhisper/registers/mode", {{"mode", "nibe"}, {"model", "SMO40"}}) == 403);

  locked_exp.set_experimental_models(true);
  assert(locked_exp.register_write_allowed(47011));
  std::string j2 = p1.list_json();
  assert(j2.find("\"experimental_models\":1") != std::string::npos);
  assert(j2.find("{\"m\":\"SMO40\"") != std::string::npos);
  assert(p1.post("/heatwhisper/registers/mode", {{"mode", "modbus"}, {"model", "SMO40"}}) == 400);
  printf("experimental gate harness ok\n");
  return 0;
}
"""
    with tempfile.TemporaryDirectory() as td:
        import glob, shutil
        comp_td = os.path.join(td, "comp")
        os.makedirs(comp_td, exist_ok=True)
        for p in glob.glob(os.path.join(COMP, "*.h")) + glob.glob(os.path.join(COMP, "*.cpp")):
            if os.path.basename(p) != "catalog.h":
                shutil.copy2(p, comp_td)
        with open(os.path.join(comp_td, "catalog.h"), "w") as fh:
            fh.write(cat)
        for rel, content in stubs.items():
            if rel == "catalog.h":
                continue
            path = os.path.join(td, rel)
            os.makedirs(os.path.dirname(path), exist_ok=True)
            with open(path, "w") as fh:
                fh.write(content)
        src = os.path.join(td, "harness.cpp")
        exe = os.path.join(td, "harness")
        with open(src, "w") as fh:
            fh.write(exp_harness)
        comp_cpps = [os.path.join(comp_td, name) for name in COMPONENT_CPPS]
        proc = subprocess.run(
            ["g++", "-std=c++17", "-Wall", "-Werror", "-DUSE_NETWORK",
             src, *comp_cpps, "-o", exe, f"-I{td}", f"-I{comp_td}"],
            capture_output=True, text=True)
        assert proc.returncode == 0, f"compile failed:\n{proc.stderr}"
        proc = subprocess.run([exe], capture_output=True, text=True)
        assert proc.returncode == 0, f"harness failed:\n{proc.stdout}\n{proc.stderr}"
        assert "experimental gate harness ok" in proc.stdout


def test_control_grant_harness():
    _compile_and_run()


def test_control_grant_header_has_no_esphome_deps():
    src = open(GRANT_H).read()
    for bad in ("UARTDevice", "ESP_LOG", "App.", "Component.h", "esphome/", "HW_FW_VERSION"):
        assert bad not in src, f"control_grant.h must stay a pure host seam, found {bad}"


def test_component_wires_control_authorization():
    hdr = open(HDR).read()
    cpp = open(CPP).read()
    assert '#include "control_grant.h"' in hdr
    for api in ("set_security_profile", "security_profile() const", "api_provisioned() const",
                "security_mode() const", "security_mode_text() const", "control_enabled() const",
                "enable_control", "disable_control", "picker_unlocked() const",
                "set_picker_unlocked", "invalidate_control_grant", "revoke_control_grant",
                "register_write_allowed", "request_alarm_reset"):
        assert api in hdr, f"missing component API: {api}"
    assert "SecurityProfile security_profile_{SecurityProfile::UNIVERSAL}" in hdr
    assert "kPickerUnlockTimeoutMs = 900000" in hdr

    queue = hdr.split("QueueResult queue_write")[1].split("void add_sensor")[0]
    assert "register_write_allowed(addr)" in queue
    assert queue.index("register_write_allowed(addr)") < queue.index("writes_.enqueue(")

    setup = cpp.split("void HeatWhisperComponent::setup()")[1].split("void HeatWhisperComponent::loop()")[0]
    assert "load_grant_()" in setup
    mode_check = cpp.split("SecurityMode HeatWhisperComponent::security_mode")[1] \
                       .split("bool HeatWhisperComponent::enable_control")[0]
    assert "HW_FW_VERSION" not in mode_check  # OTA does not invalidate a matching grant

    picker_cpp = open(os.path.join(COMP, "picker_handler.cpp")).read()
    post_gate = picker_cpp.split("HeatWhisperPickerHandler::require_post_access_")[1] \
                          .split("HeatWhisperPickerHandler::dispatch_cmd_")[0]
    assert "!this->parent_->api_provisioned()" in post_gate
    assert "!this->parent_->picker_unlocked()" in post_gate
    save = picker_cpp.split("HeatWhisperPickerHandler::handle_save_")[1] \
                     .split("HeatWhisperPickerHandler::handle_mode_save_")[0]
    assert "require_post_access_(request, true)" in save
    assert "model_known()" in save
    assert "parent_->meta_for" in save

    nibe_cpp = open(os.path.join(COMP, "nibe_bus.cpp")).read()
    announce = nibe_cpp.split("if (f[3] == 0x6D)")[1].split("} else {")[0]
    assert "revoke_control_grant()" in announce


def test_startup_alarm_reset_is_removed():
    cpp = open(CPP).read()
    setup = cpp.split("void HeatWhisperComponent::setup()")[1] \
                .split("void HeatWhisperComponent::loop()")[0]
    assert "queue_write(45171" not in setup


def test_picker_multithreaded_dispatch():
    mt_harness = r"""
#include "heatwhisper.h"
#include "picker.h"
#include <atomic>
#include <cassert>
#include <cstdio>
#include <cstring>
#include <thread>

using namespace esphome;
using namespace esphome::heatwhisper;

struct TestHW : HeatWhisperComponent {
  using HeatWhisperComponent::on_frame_;
  using HeatWhisperComponent::writes_;
};

int main() {
  stub_pref_store().clear();
  stub_millis = 1000;
  App.sensors.clear(); App.numbers.clear(); App.switches.clear(); App.selects.clear(); App.buttons.clear();

  ControlGrant g{};
  g.version = kControlGrantVersion;
  g.protocol = 0;
  std::strncpy(g.confirmed_model, "F750", sizeof(g.confirmed_model) - 1);
  global_preferences->make_preference<ControlGrant>(HW_GRANT_TYPE, true).save(&g);

  TestHW hw;
  hw.set_api_provisioned_for_test(true);
  hw.set_model("F750");

  web_server_base::WebServerBase base;
  HeatWhisperPickerHandler handler(&base, &hw);

  std::atomic<bool> ready{false};
  std::atomic<bool> stop{false};
  std::thread loop_thread([&]() {
    hw.setup();
    hw.set_picker_unlocked(true);
    uint8_t frame[10] = {0x5C, 0x00, 0x20, 0x68, 0x04, 0x44, 0x9C, 0x7D, 0x00, 0xE9};
    hw.on_frame_(frame, sizeof(frame));
    ready.store(true);
    while (!stop.load()) {
      hw.on_frame_(frame, sizeof(frame));
      hw.loop();
      std::this_thread::yield();
    }
  });
  while (!ready.load()) std::this_thread::yield();

  for (int i = 0; i < 100; i++) {
    {
      AsyncWebServerRequest req;
      req.method_ = HTTP_GET;
      req.url_ = "/heatwhisper/registers";
      req.args_["format"] = "json";
      handler.handleRequest(&req);
      assert(req.last_code_ == 200);
      assert(req.last_body_.find("\"model\":\"F750\"") != std::string::npos);
    }
    {
      AsyncWebServerRequest req;
      req.method_ = HTTP_POST;
      req.url_ = "/heatwhisper/registers/save";
      req.args_["addrs"] = "40004,47011:r";
      req.headers_["X-HeatWhisper-Request"] = "1";
      handler.handleRequest(&req);
      assert(req.last_code_ == 200);
    }
    {
      AsyncWebServerRequest req;
      req.method_ = HTTP_POST;
      req.url_ = "/heatwhisper/reset_alarm";
      req.headers_["X-HeatWhisper-Request"] = "1";
      handler.handleRequest(&req);
      assert(req.last_code_ == 200);
    }
  }

  // Also test enable/disable control from httpd thread.
  {
    AsyncWebServerRequest req;
    req.method_ = HTTP_POST;
    req.url_ = "/heatwhisper/control/disable";
    req.headers_["X-HeatWhisper-Request"] = "1";
    handler.handleRequest(&req);
    assert(req.last_code_ == 200);
  }
  {
    AsyncWebServerRequest req;
    req.method_ = HTTP_POST;
    req.url_ = "/heatwhisper/control/enable";
    req.args_["model"] = "F750";
    req.args_["protocol"] = "0";
    req.args_["firmware"] = HW_FW_VERSION;
    req.headers_["X-HeatWhisper-Request"] = "1";
    handler.handleRequest(&req);
    assert(req.last_code_ == 200);
  }

  stop.store(true);
  loop_thread.join();
  printf("multithreaded picker harness ok\n");
  return 0;
}
"""
    with tempfile.TemporaryDirectory() as td:
        for rel, content in STUBS.items():
            path = os.path.join(td, rel)
            os.makedirs(os.path.dirname(path), exist_ok=True)
            with open(path, "w") as fh:
                fh.write(content)
        src = os.path.join(td, "mt_harness.cpp")
        exe = os.path.join(td, "mt_harness")
        with open(src, "w") as fh:
            fh.write(mt_harness)
        proc = subprocess.run(
            ["g++", "-std=c++17", "-Wall", "-Werror", "-pthread", "-DUSE_NETWORK",
             "-DHW_TEST_THREADS=1", src, *COMPONENT_CPP_PATHS, "-o", exe,
             f"-I{td}", f"-I{COMP}"],
            capture_output=True, text=True)
        assert proc.returncode == 0, f"compile failed:\n{proc.stderr}"
        proc = subprocess.run([exe], capture_output=True, text=True, timeout=15)
        assert proc.returncode == 0, f"harness failed:\n{proc.stdout}\n{proc.stderr}"
        assert "multithreaded picker harness ok" in proc.stdout


def test_factory_reset_pairing_clears_api_noise_psk():
    api_server_stub = r"""
#pragma once
namespace esphome {
namespace api {
struct NoiseContext {
  bool psk_present{true};
  bool has_psk() const { return psk_present; }
};
class APIServer {
 public:
  NoiseContext ctx;
  int clear_calls{0};
  bool last_make_active{true};
  NoiseContext &get_noise_ctx() { return ctx; }
  bool clear_noise_psk(bool make_active = true) {
    clear_calls++;
    last_make_active = make_active;
    ctx.psk_present = false;
    return true;
  }
};
inline APIServer stub_api_server;
inline APIServer *global_api_server = &stub_api_server;
}  // namespace api
}  // namespace esphome
"""
    harness = r"""
#include "heatwhisper.h"
#include "picker.h"
#include "esphome/components/api/api_server.h"
#include <cassert>
#include <cstdio>
#include <cstring>

using namespace esphome;
using namespace esphome::heatwhisper;

int main() {
  stub_pref_store().clear();
  api::stub_api_server.ctx.psk_present = true;
  api::stub_api_server.clear_calls = 0;
  api::stub_api_server.last_make_active = true;
  App.reboot_count = 0;

  ControlGrant g{};
  g.version = kControlGrantVersion;
  g.protocol = 0;
  std::strncpy(g.confirmed_model, "F750", sizeof(g.confirmed_model) - 1);
  global_preferences->make_preference<ControlGrant>(HW_GRANT_TYPE, true).save(&g);

  HeatWhisperComponent hw;
  hw.set_model("F750");
  hw.setup();
  assert(hw.api_provisioned());
  assert(hw.security_mode() == SecurityMode::CONTROL);

  int syncs_before = stub_preferences.sync_count;
  hw.factory_reset_pairing();

  assert(api::stub_api_server.clear_calls == 1);
  assert(api::stub_api_server.last_make_active == false);
  assert(!hw.api_provisioned());
  assert(hw.security_mode() == SecurityMode::UNCLAIMED);
  assert(stub_preferences.sync_count > syncs_before);
  assert(App.reboot_count == 1);
  printf("factory reset pairing noise psk harness ok\n");
  return 0;
}
"""
    stubs = dict(STUBS)
    stubs["esphome/components/api/api_server.h"] = api_server_stub
    with tempfile.TemporaryDirectory() as td:
        for rel, content in stubs.items():
            path = os.path.join(td, rel)
            os.makedirs(os.path.dirname(path), exist_ok=True)
            with open(path, "w") as fh:
                fh.write(content)
        src = os.path.join(td, "noise_reset.cpp")
        exe = os.path.join(td, "noise_reset")
        with open(src, "w") as fh:
            fh.write(harness)
        proc = subprocess.run(
            ["g++", "-std=c++17", "-Wall", "-Werror", "-DUSE_NETWORK", "-DUSE_API_NOISE",
             src, *COMPONENT_CPP_PATHS, "-o", exe, f"-I{td}", f"-I{COMP}"],
            capture_output=True, text=True)
        assert proc.returncode == 0, f"compile failed:\n{proc.stderr}"
        proc = subprocess.run([exe], capture_output=True, text=True)
        assert proc.returncode == 0, f"harness failed:\n{proc.stdout}\n{proc.stderr}"
        assert "factory reset pairing noise psk harness ok" in proc.stdout
