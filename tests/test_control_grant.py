# tests/test_control_grant.py — Task 3: control grant, effective mode, and
# device-side write authorization. Compiles the real component against minimal
# ESPHome stubs with an in-memory preference store so persistence/reboot and
# picker authorization are executed rather than only checked as source text.
import os
import subprocess
import tempfile

from tests.test_runtime_catalog import STUBS as BASE_STUBS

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
  template <typename T> ESPPreferenceObject make_preference(uint32_t type, bool) {
    ESPPreferenceObject pref;
    pref.type_ = type;
    return pref;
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
#include "heatwhisper.cpp"
#include <cassert>
#include <cstdio>
#include <cstring>

using namespace esphome;
using namespace esphome::heatwhisper;

struct TestHW : HeatWhisperComponent {
  using HeatWhisperComponent::activate_model_;
  using HeatWhisperComponent::modbus_;
  using HeatWhisperComponent::on_frame_;
  using HeatWhisperComponent::on_modbus_frame_;
  using HeatWhisperComponent::pending_addr_;
  using HeatWhisperComponent::poll_one_;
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
  // 1. Pure mode/write policy: factory ignores grants; only CONTROL can write.
  {
    ControlGrant g = valid_grant();
    static_assert(sizeof(ControlGrant{}) == 32, "grant NVS layout");
    assert(effective_mode(SecurityProfile::FACTORY, &g, true, true) == SecurityMode::FACTORY);
    assert(effective_mode(SecurityProfile::FACTORY, nullptr, false, false) == SecurityMode::FACTORY);
    assert(effective_mode(SecurityProfile::ADOPTED, nullptr, true, true) == SecurityMode::ADOPTED);
    assert(effective_mode(SecurityProfile::ADOPTED, &g, true, true) == SecurityMode::CONTROL);
    assert(effective_mode(SecurityProfile::ADOPTED, &g, false, true) == SecurityMode::ADOPTED);
    assert(effective_mode(SecurityProfile::ADOPTED, &g, true, false) == SecurityMode::ADOPTED);

    ControlGrant corrupt = g;
    corrupt.version++;
    assert(effective_mode(SecurityProfile::ADOPTED, &corrupt, true, true) == SecurityMode::ADOPTED);
    corrupt = g; corrupt.protocol = 2;
    assert(effective_mode(SecurityProfile::ADOPTED, &corrupt, true, true) == SecurityMode::ADOPTED);
    corrupt = g; corrupt.pending_reboot = 2;
    assert(effective_mode(SecurityProfile::ADOPTED, &corrupt, true, true) == SecurityMode::ADOPTED);
    corrupt = g; corrupt.confirmed_model[0] = '\0';
    assert(effective_mode(SecurityProfile::ADOPTED, &corrupt, true, true) == SecurityMode::ADOPTED);
    corrupt = g; std::memset(corrupt.confirmed_model, 'X', sizeof(corrupt.confirmed_model));
    assert(effective_mode(SecurityProfile::ADOPTED, &corrupt, true, true) == SecurityMode::ADOPTED);
    corrupt = valid_grant("F750", 0, 1);
    assert(effective_mode(SecurityProfile::ADOPTED, &corrupt, true, true) == SecurityMode::ADOPTED);

    assert(!can_write(SecurityMode::FACTORY, true, true, 1));
    assert(!can_write(SecurityMode::ADOPTED, true, true, 1));
    assert(!can_write(SecurityMode::CONTROL, false, true, 1));
    assert(!can_write(SecurityMode::CONTROL, true, false, 1));
    assert(!can_write(SecurityMode::CONTROL, true, true, 0));
    assert(can_write(SecurityMode::CONTROL, true, true, 1));
    assert(can_write(SecurityMode::CONTROL, true, true, 3));
  }

  // 2. Default/factory boot is read-only and persistently clears any grant.
  {
    reset_all();
    store_grant(valid_grant());
    TestHW hw;
    hw.set_model("F750");
    hw.setup();
    assert(hw.security_profile() == SecurityProfile::FACTORY);
    assert(hw.security_mode() == SecurityMode::FACTORY);
    assert(!hw.control_enabled());
    assert(!stored_grant_valid());
    assert(!hw.register_write_allowed(47011));
    hw.queue_write(47011, 5);
    assert(hw.writes_.empty());
  }

  // 3. Adopted with missing or corrupt grant stays ADOPTED and clears corruption.
  {
    reset_all();
    TestHW missing;
    missing.set_security_profile(SecurityProfile::ADOPTED);
    missing.set_model("F750");
    missing.setup();
    assert(missing.security_mode() == SecurityMode::ADOPTED);
    assert(!missing.control_enabled());
    missing.queue_write(47011, 5);
    assert(missing.writes_.empty());

    ControlGrant corrupt = valid_grant();
    corrupt.version = 99;
    store_grant(corrupt);
    TestHW broken;
    broken.set_security_profile(SecurityProfile::ADOPTED);
    broken.set_model("F750");
    broken.setup();
    assert(broken.security_mode() == SecurityMode::ADOPTED);
    assert(!stored_grant_valid());
    broken.queue_write(47011, 5);
    assert(broken.writes_.empty());
  }

  // 4. A matching adopted grant enables CONTROL; model/protocol mismatch clears it.
  {
    reset_all();
    store_grant(valid_grant());
    TestHW matching;
    matching.set_security_profile(SecurityProfile::ADOPTED);
    matching.set_model("F750");
    matching.setup();
    assert(matching.security_mode() == SecurityMode::CONTROL);
    assert(matching.control_enabled());

    reset_all();
    store_grant(valid_grant());
    TestHW autodetect;
    autodetect.set_security_profile(SecurityProfile::ADOPTED);
    autodetect.setup();
    assert(autodetect.security_mode() == SecurityMode::ADOPTED);  // unknown fails closed
    assert(stored_grant_valid());  // but OTA/autodetect may still confirm this model
    hear_model(autodetect, "F750");
    assert(autodetect.security_mode() == SecurityMode::CONTROL);

    reset_all();
    store_grant(valid_grant());
    TestHW changed_before_reboot;
    changed_before_reboot.set_security_profile(SecurityProfile::ADOPTED);
    changed_before_reboot.setup();
    assert(stored_grant_valid());
    hear_model(changed_before_reboot, "F1345");
    assert(changed_before_reboot.active_model()->meta == HW_MODEL_F1345);
    assert(!stored_grant_valid());
    assert(changed_before_reboot.security_mode() == SecurityMode::ADOPTED);
    assert(!changed_before_reboot.model_reboot_required());

    reset_all();
    store_grant(valid_grant());
    TestHW wrong_model;
    wrong_model.set_security_profile(SecurityProfile::ADOPTED);
    wrong_model.set_model("F1345");
    wrong_model.setup();
    assert(!stored_grant_valid());  // known boot-time mismatch is cleared immediately
    assert(wrong_model.security_mode() == SecurityMode::ADOPTED);
    assert(!stored_grant_valid());
    assert(wrong_model.activate_model_("F750"));
    assert(wrong_model.security_mode() == SecurityMode::ADOPTED);  // grant was cleared, not repaired

    reset_all();
    store_grant(valid_grant("F750", 1));
    TestHW wrong_protocol;
    wrong_protocol.set_security_profile(SecurityProfile::ADOPTED);
    wrong_protocol.set_model("F750");
    wrong_protocol.setup();
    assert(!stored_grant_valid());  // known boot-time protocol mismatch is cleared immediately
    assert(wrong_protocol.security_mode() == SecurityMode::ADOPTED);
    assert(!stored_grant_valid());
  }

  // 4b. Alarm reset is explicit, CONTROL+native NIBE only, and stale-bus aware.
  {
    reset_all();
    TestHW factory;
    factory.set_model("F750");
    factory.setup();
    assert(!factory.request_alarm_reset());
    assert(factory.writes_.empty());
    assert(App.buttons.empty());
    TestPicker factory_picker(&factory);
    assert(factory_picker.post("/heatwhisper/reset_alarm", {}) == 403);

    reset_all();
    TestHW adopted;
    adopted.set_security_profile(SecurityProfile::ADOPTED);
    adopted.set_model("F750");
    adopted.setup();
    assert(!adopted.request_alarm_reset());
    assert(adopted.writes_.empty());
    assert(App.buttons.empty());
    TestPicker adopted_picker(&adopted);
    assert(adopted_picker.post("/heatwhisper/reset_alarm", {}) == 403);

    reset_all();
    store_grant(valid_grant());
    TestHW control;
    control.set_security_profile(SecurityProfile::ADOPTED);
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

    App.buttons.front()->press();
    assert(control.writes_.size() == 1);
    assert(control.writes_.front().addr == 45171 && control.writes_.front().raw == 1);
    control.writes_.pop_sent();

    TestPicker picker(&control);
    assert(picker.post("/heatwhisper/reset_alarm", {}) == 200);
    assert(picker.last_body_ == "alarm reset queued");
    assert(picker.post("/heatwhisper/reset_alarm", {}) == 200);
    assert(control.writes_.size() == 2);  // one-shot resets bypass dedupe

    control.revoke_control_grant();
    assert(!control.request_alarm_reset());
    App.buttons.front()->press();
    assert(control.writes_.empty());

    reset_all();
    store_grant(valid_grant("F750", 1));
    TestHW modbus;
    modbus.set_security_profile(SecurityProfile::ADOPTED);
    modbus.set_protocol_is_modbus(true);
    modbus.set_model("F750");
    modbus.setup();
    assert(modbus.security_mode() == SecurityMode::CONTROL);
    assert(!modbus.request_alarm_reset());
    assert(modbus.writes_.empty());
    assert(App.buttons.empty());
    TestPicker modbus_picker(&modbus);
    assert(modbus_picker.post("/heatwhisper/reset_alarm", {}) == 403);

    reset_all();
    store_grant(valid_grant());
    TestHW autodetect;
    autodetect.set_security_profile(SecurityProfile::ADOPTED);
    autodetect.setup();
    assert(App.buttons.empty());
    hear_model(autodetect, "F750");
    assert(autodetect.security_mode() == SecurityMode::CONTROL);
    assert(App.buttons.empty());  // metadata activated, but model-specific entities wait for reboot
    TestHW rebooted;
    rebooted.set_security_profile(SecurityProfile::ADOPTED);
    rebooted.set_model("F750");
    rebooted.setup();
    assert(rebooted.security_mode() == SecurityMode::CONTROL);
    assert(App.buttons.size() == 1);
  }

  // 4c. Defaults stay read-only outside CONTROL; even CONTROL defaults keep
  //     43005 as a sensor unless a v2 saved selection explicitly opts in.
  {
    reset_all();
    TestHW factory;
    factory.set_model("F750");
    factory.setup();
    assert(App.sensors.size() == HW_DEFAULTS_N);
    assert(App.numbers.empty() && App.switches.empty() && App.selects.empty());

    reset_all();
    HeatWhisperSelection saved_default{};
    saved_default.version = 2;
    saved_default.count = 1;
    saved_default.addrs[0] = 47011;
    store_selection(saved_default);
    TestHW adopted;
    adopted.set_security_profile(SecurityProfile::ADOPTED);
    adopted.set_model("F750");
    adopted.setup();
    assert(App.sensors.size() == 1);
    assert(App.sensors.front() == "Heat Offset S1");
    assert(App.numbers.empty() && App.switches.empty() && App.selects.empty());

    reset_all();
    store_grant(valid_grant());
    TestHW control;
    control.set_security_profile(SecurityProfile::ADOPTED);
    control.set_model("F750");
    control.setup();
    assert(App.sensors.size() == HW_DEFAULTS_N);
    assert(App.numbers.empty() && App.switches.empty() && App.selects.empty());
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
    opted_in.set_security_profile(SecurityProfile::ADOPTED);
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
    migrated.set_security_profile(SecurityProfile::ADOPTED);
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
    hw.set_security_profile(SecurityProfile::ADOPTED);
    hw.set_model("F1345");
    hw.setup();
    assert(App.sensors.size() == 2);
    assert(std::find(App.sensors.begin(), App.sensors.end(), "BT1 Outdoor") != App.sensors.end());
    assert(std::find(App.sensors.begin(), App.sensors.end(), "Heat Offset S1") != App.sensors.end());
    assert(App.numbers.empty() && App.switches.empty() && App.selects.empty());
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
    hw.set_security_profile(SecurityProfile::ADOPTED);
    hw.set_model("F750");
    hw.setup();
    assert(hw.security_mode() == SecurityMode::CONTROL);
    hear_model(hw, "F1345");
    assert(hw.model_reboot_required());
    assert(hw.security_mode() == SecurityMode::ADOPTED);
    assert(!stored_grant_valid());
    assert(!hw.enable_control("F750", 0, HW_FW_VERSION));  // stale active model is not confirmable
  }

  // 6. CONTROL rejects stale bus, unknown/fallback, and read-only addresses;
  //    it accepts only a writable active-model row after pump communication.
  {
    reset_all();
    store_grant(valid_grant());
    TestHW hw;
    hw.set_security_profile(SecurityProfile::ADOPTED);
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
    assert(hw.security_mode() == SecurityMode::ADOPTED);
    assert(!hw.register_write_allowed(40004));  // fallback rows are read-only
  }

  // 7. Same address is authorized only under its confirmed model/protocol.
  {
    reset_all();
    store_grant(valid_grant("F1345"));
    TestHW f1345;
    f1345.set_security_profile(SecurityProfile::ADOPTED);
    f1345.set_model("F1345");
    f1345.setup();
    hear_data(f1345);
    assert(f1345.register_write_allowed(47011));
    assert(f1345.meta_for(47011)->rw == 1);

    reset_all();
    store_grant(valid_grant("F750", 1));
    TestHW modbus;
    modbus.set_security_profile(SecurityProfile::ADOPTED);
    modbus.set_protocol_is_modbus(true);
    modbus.set_model("F750");
    modbus.setup();
    assert(modbus.security_mode() == SecurityMode::CONTROL);
    assert(!modbus.register_write_allowed(47011));
    modbus.poll_one_();
    uint8_t response[7] = {1, 3, 2, 0, 0, 0, 0};
    uint16_t crc = HeatWhisperComponent::crc16_modbus(response, 5);
    response[5] = crc & 0xFF;
    response[6] = crc >> 8;
    modbus.on_modbus_frame_(response, sizeof(response));
    assert(modbus.bus_healthy());
    assert(modbus.register_write_allowed(47011));
    modbus.queue_write(47011, 5);
    assert(modbus.writes_.size() == 1);
    modbus.writes_.pop_sent();

    stub_millis = 29999;
    assert(modbus.bus_healthy());  // Modbus timeout is 30000 ms
    stub_millis = 30000;
    assert(!modbus.bus_healthy());
    assert(!modbus.register_write_allowed(47011));
    modbus.queue_write(47011, 9);
    assert(modbus.writes_.empty());
  }

  // 8. enable_control validates active model, protocol, and exact firmware;
  //    pending_reboot persists, blocks writes, and clears only on the next boot.
  {
    reset_all();
    TestHW hw;
    hw.set_security_profile(SecurityProfile::ADOPTED);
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
    assert(hw.security_mode() == SecurityMode::ADOPTED);
    assert(!hw.control_enabled());
    hear_model(hw, "F750");
    assert(!hw.register_write_allowed(47011));
    hw.queue_write(47011, 5);
    assert(hw.writes_.empty());
    assert(stored_grant().pending_reboot == 1);  // checking mode must not consume the grant

    TestHW rebooted;
    rebooted.set_security_profile(SecurityProfile::ADOPTED);
    rebooted.set_model("F750");
    rebooted.setup();
    assert(stored_grant().pending_reboot == 0);
    assert(rebooted.security_mode() == SecurityMode::CONTROL);
    hear_data(rebooted);
    assert(rebooted.register_write_allowed(47011));
    rebooted.queue_write(47011, 5);
    assert(rebooted.writes_.size() == 1);

    TestHW factory;
    assert(!factory.enable_control("F750", 0, HW_FW_VERSION));
    stub_pref_store().erase(HW_MODE_TYPE);  // isolate autodetection from the prior saved model
    TestHW unknown;
    unknown.set_security_profile(SecurityProfile::ADOPTED);
    unknown.setup();
    assert(!unknown.enable_control("F750", 0, HW_FW_VERSION));
  }

  // 8b. Re-enabling control revokes writes queued under the previous grant.
  {
    reset_all();
    store_grant(valid_grant());
    TestHW hw;
    hw.set_security_profile(SecurityProfile::ADOPTED);
    hw.set_model("F750");
    hw.setup();
    hear_data(hw);
    hw.queue_write(47011, 5);
    assert(hw.writes_.size() == 1);

    assert(hw.enable_control("F750", 0, HW_FW_VERSION));
    assert(stored_grant().pending_reboot == 1);
    assert(hw.security_mode() == SecurityMode::ADOPTED);
    assert(hw.writes_.empty());  // the pending-reboot grant revokes queued writes
    hw.queue_write(47011, 9);
    assert(hw.writes_.empty());
  }

  // 9. Control enablement is an authenticated adopted-only action for the
  //    active NIBE transport (native protocol 0 or Modbus-RTU protocol 1).
  {
    reset_all();
    TestHW factory;
    factory.set_model("F750");
    factory.setup();
    TestPicker factory_picker(&factory);
    assert(factory_picker.post("/heatwhisper/control/enable",
                               {{"model", "F750"}, {"protocol", "0"},
                                {"firmware", HW_FW_VERSION}}) == 403);
    assert(!stored_grant_valid());

    reset_all();
    TestHW unknown;
    unknown.set_security_profile(SecurityProfile::ADOPTED);
    unknown.setup();
    TestPicker unknown_picker(&unknown);
    assert(unknown_picker.post("/heatwhisper/control/enable",
                               {{"model", "F750"}, {"protocol", "0"},
                                {"firmware", HW_FW_VERSION}}) == 409);

    reset_all();
    TestHW modbus;
    modbus.set_security_profile(SecurityProfile::ADOPTED);
    modbus.set_protocol_is_modbus(true);
    modbus.set_model("F750");
    modbus.setup();
    TestPicker modbus_picker(&modbus);
    assert(modbus_picker.post("/heatwhisper/control/enable",
                              {{"model", "F750"}, {"protocol", "0"},
                               {"firmware", HW_FW_VERSION}}) == 400);
    assert(modbus_picker.post("/heatwhisper/control/enable",
                              {{"model", "F750"}, {"protocol", "2"},
                               {"firmware", HW_FW_VERSION}}) == 400);
    assert(modbus_picker.post("/heatwhisper/control/enable",
                              {{"model", "F750"}, {"protocol", "1"},
                               {"firmware", HW_FW_VERSION}}) == 200);
    assert(modbus_picker.last_body_ == "saved,reboot");
    ControlGrant modbus_pending = stored_grant();
    assert(modbus_pending.pending_reboot == 1 && modbus_pending.protocol == 1);
    assert(std::strcmp(modbus_pending.confirmed_model, "F750") == 0);
    assert(modbus.security_mode() == SecurityMode::ADOPTED);

    HeatWhisperSelection controls{};
    controls.version = 2;
    controls.count = 1;
    controls.addrs[0] = 47011;
    store_selection(controls);
    TestHW modbus_rebooted;
    modbus_rebooted.set_security_profile(SecurityProfile::ADOPTED);
    modbus_rebooted.set_protocol_is_modbus(true);
    modbus_rebooted.set_model("F750");
    modbus_rebooted.setup();
    assert(stored_grant().pending_reboot == 0);
    assert(modbus_rebooted.security_mode() == SecurityMode::CONTROL);
    assert(App.numbers.size() == 1 && App.numbers.front() == "Heat Offset S1");
    assert(App.buttons.empty());
    TestPicker modbus_rebooted_picker(&modbus_rebooted);
    assert(modbus_rebooted_picker.post("/heatwhisper/reset_alarm", {}) == 403);

    reset_all();
    TestHW adopted;
    adopted.set_security_profile(SecurityProfile::ADOPTED);
    adopted.set_model("F750");
    adopted.setup();
    TestPicker picker(&adopted);
    picker.handler.setup();
    assert(picker.base.authenticated_handlers == 1);
    assert(picker.base.unauthenticated_handlers == 0);
    AsyncWebServerRequest route;
    route.method_ = HTTP_POST;
    route.url_ = "/heatwhisper/control/enable";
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
    assert(picker.post("/heatwhisper/control/enable",
                       {{"model", "F750"}, {"protocol", "0"},
                        {"firmware", HW_FW_VERSION}}) == 200);
    assert(picker.last_body_ == "saved,reboot");
    ControlGrant pending = stored_grant();
    assert(pending.pending_reboot == 1 && pending.protocol == 0);
    assert(std::strcmp(pending.confirmed_model, "F750") == 0);
    assert(adopted.security_mode() == SecurityMode::ADOPTED);
  }

  // 10. A saved protocol change revokes the grant and queued writes immediately.
  {
    reset_all();
    store_grant(valid_grant());
    TestHW hw;
    hw.set_security_profile(SecurityProfile::ADOPTED);
    hw.set_model("F750");
    hw.setup();
    hear_data(hw);
    hw.queue_write(47011, 5);
    assert(hw.writes_.size() == 1);
    TestPicker picker(&hw);
    assert(picker.post("/heatwhisper/registers/mode",
                       {{"mode", "modbus"}, {"model", "F750"}}) == 200);
    assert(!stored_grant_valid());
    assert(hw.security_mode() == SecurityMode::ADOPTED);
    assert(hw.writes_.empty());
  }

  // 11. Picker mutation is device-gated: factory denied; unknown model locked;
  //    adopted selection still validates every address against active metadata.
  {
    reset_all();
    TestHW factory;
    factory.set_model("F750");
    factory.setup();
    TestPicker factory_picker(&factory);
    assert(factory_picker.post("/heatwhisper/registers/save", {{"addrs", "40004"}}) == 403);
    assert(factory_picker.post("/heatwhisper/registers/mode", {{"mode", "nibe"}}) == 403);

    reset_all();
    HeatWhisperSelection non_fallback{};
    non_fallback.version = 2;
    non_fallback.count = 1;
    non_fallback.addrs[0] = 47011;
    store_selection(non_fallback);
    TestHW unknown;
    unknown.set_security_profile(SecurityProfile::ADOPTED);
    unknown.setup();
    assert(App.sensors.size() == 10);  // saved model-specific rows cannot suppress fallback discovery
    assert(App.numbers.empty() && App.switches.empty() && App.selects.empty());
    TestPicker unknown_picker(&unknown);
    assert(unknown_picker.post("/heatwhisper/registers/save", {{"addrs", "40004"}}) == 409);
    assert(unknown_picker.post("/heatwhisper/registers/mode", {{"mode", "nibe"}, {"model", "F750"}}) == 409);
    assert(unknown_picker.post("/heatwhisper/registers/mode", {{"mode", "modbus"}, {"model", "F750"}}) == 409);

    reset_all();
    TestHW adopted;
    adopted.set_security_profile(SecurityProfile::ADOPTED);
    adopted.set_model("F750");
    adopted.setup();
    TestPicker picker(&adopted);
    assert(picker.post("/heatwhisper/registers/save", {{"addrs", "40004,47011:r"}}) == 200);
    assert(picker.post("/heatwhisper/registers/save", {{"addrs", "49999"}}) == 400);
    assert(picker.post("/heatwhisper/registers/save", {{"addrs", "40004:bad"}}) == 400);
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
            ["g++", "-std=c++17", "-Wall", "-Werror", "-DUSE_NETWORK", src, "-o", exe,
             f"-I{td}", f"-I{COMP}"], capture_output=True, text=True)
        assert proc.returncode == 0, f"compile failed:\n{proc.stderr}"
        proc = subprocess.run([exe], capture_output=True, text=True)
        assert proc.returncode == 0, f"harness failed:\n{proc.stdout}\n{proc.stderr}"
        assert "control grant harness ok" in proc.stdout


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
    for api in ("set_security_profile", "security_profile() const", "security_mode() const",
                "control_enabled() const", "enable_control", "invalidate_control_grant",
                "revoke_control_grant", "register_write_allowed", "request_alarm_reset"):
        assert api in hdr, f"missing component API: {api}"
    assert "SecurityProfile security_profile_{SecurityProfile::FACTORY}" in hdr

    queue = hdr.split("void queue_write")[1].split("void add_sensor")[0]
    assert "register_write_allowed(addr)" in queue
    assert queue.index("register_write_allowed(addr)") < queue.index("writes_.enqueue(")

    setup = cpp.split("void HeatWhisperComponent::setup")[1].split("static std::string hw_hex")[0]
    assert "load_grant_()" in setup
    mode_check = cpp.split("SecurityMode HeatWhisperComponent::security_mode")[1] \
                       .split("bool HeatWhisperComponent::enable_control")[0]
    assert "HW_FW_VERSION" not in mode_check  # OTA does not invalidate a matching grant

    save = cpp.split("HeatWhisperPickerHandler::handle_save_")[1] \
              .split("HeatWhisperPickerHandler::handle_mode_save_")[0]
    assert "security_profile() == SecurityProfile::FACTORY" in save
    assert "model_known()" in save
    assert "parent_->meta_for" in save

    announce = cpp.split("if (f[3] == 0x6D)")[1].split("} else {")[0]
    assert "revoke_control_grant()" in announce


def test_startup_alarm_reset_is_removed():
    cpp = open(CPP).read()
    setup = cpp.split("void HeatWhisperComponent::setup")[1] \
                .split("static std::string hw_hex")[0]
    assert "queue_write(45171" not in setup
