# tests/test_safeguard_picker.py — Task 5: authenticated picker safeguard
# commands and JSON. Host-compiles the real component against ESPHome stubs
# so access, validation, persistence, recovery mapping, and JSON are executed.
import os
import subprocess
import tempfile

from tests.test_runtime_catalog import COMPONENT_CPP_PATHS
from tests.test_safeguard_runtime import STUBS as BASE_STUBS

REPO = os.path.join(os.path.dirname(__file__), "..")
COMP = os.path.join(REPO, "components", "heatwhisper")
HDR = os.path.join(COMP, "heatwhisper.h")
PICKER_CPP = os.path.join(COMP, "picker_handler.cpp")

STUBS = dict(BASE_STUBS)
# Count authenticated handler registrations so picker setup stays auth-only.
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
#include <string>
#include <vector>

using namespace esphome;
using namespace esphome::heatwhisper;

struct TestHW : HeatWhisperComponent {
  using HeatWhisperComponent::activate_model_;
  using HeatWhisperComponent::observe_safeguard_;
  using HeatWhisperComponent::on_frame_;
  using HeatWhisperComponent::record_bus_success_;
  using HeatWhisperComponent::safeguards_;
  using HeatWhisperComponent::saved_safeguards_;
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
  auto start = j.rfind('{', p);
  if (start == std::string::npos) return "";
  int depth = 0;
  bool in_str = false, esc = false;
  for (size_t i = start; i < j.size(); i++) {
    char c = j[i];
    if (in_str) {
      if (esc) esc = false;
      else if (c == '\\') esc = true;
      else if (c == '"') in_str = false;
      continue;
    }
    if (c == '"') in_str = true;
    else if (c == '{') depth++;
    else if (c == '}') {
      depth--;
      if (depth == 0) return j.substr(start, i - start + 1);
    }
  }
  return "";
}

static void reset_app() {
  stub_millis = 0;
  App.sensors.clear(); App.numbers.clear(); App.switches.clear(); App.selects.clear();
  App.buttons.clear(); App.text_sensors.clear(); App.text_sensor_entities.clear();
  App.text_sensor_fields.clear(); App.button_titles.clear(); App.button_fields.clear();
  App.text_sensor_hashes.clear(); App.button_hashes.clear();
  App.reboot_count = 0;
}

static void reset_all() {
  stub_pref_store().clear();
  stub_pref_save_fails = false;
  stub_pref_save_fail_type = 0;
  stub_pref_save_fail_count = 0;
  stub_pref_save_hook = nullptr;
  reset_app();
}

static ControlGrant valid_grant(const char *model = "F750") {
  ControlGrant g{};
  g.version = kControlGrantVersion;
  g.protocol = 0;
  std::strncpy(g.confirmed_model, model, sizeof(g.confirmed_model) - 1);
  g.pending_reboot = 0;
  return g;
}

static void store_grant(const char *model = "F750") {
  ControlGrant g = valid_grant(model);
  global_preferences->make_preference<ControlGrant>(HW_GRANT_TYPE, true).save(&g);
}

static HeatWhisperSelection make_selection(const std::vector<uint16_t> &addrs,
                                           uint64_t ro_mask = 0) {
  HeatWhisperSelection s{};
  s.version = 2;
  s.count = (uint16_t) addrs.size();
  for (size_t i = 0; i < addrs.size(); i++) s.addrs[i] = addrs[i];
  s.set_ro_mask(ro_mask);
  return s;
}

static void store_selection(const HeatWhisperSelection &s) {
  global_preferences->make_preference<HeatWhisperSelection>(HW_SEL_V2_TYPE, true).save(&s);
}

static HeatWhisperSafeguards stored_safeguards() {
  HeatWhisperSafeguards s{};
  global_preferences->make_preference<HeatWhisperSafeguards>(HW_SAFEGUARD_TYPE, true).load(&s);
  return s;
}

static void store_safeguards(const HeatWhisperSafeguards &s) {
  global_preferences->make_preference<HeatWhisperSafeguards>(HW_SAFEGUARD_TYPE, true).save(&s);
}

static HeatWhisperSafeguards one_record(uint16_t addr, int32_t fallback,
                                        uint32_t timeout_sec, bool latched = false) {
  HeatWhisperSafeguards s{};
  s.version = 1;
  std::strncpy(s.model, "F750", sizeof(s.model) - 1);
  s.count = 1;
  s.entries[0].addr = addr;
  s.entries[0].fallback_raw = fallback;
  s.entries[0].timeout_sec = timeout_sec;
  s.entries[0].latched = latched ? 1 : 0;
  return s;
}

static void boot_control(TestHW &hw, const std::vector<uint16_t> &sel,
                         bool unlock = true, bool bus = false) {
  store_grant();
  store_selection(make_selection(sel));
  hw.set_api_provisioned_for_test(true);
  hw.set_model("F750");
  hw.setup();
  if (unlock) hw.set_picker_unlocked(true);
  if (bus) hw.record_bus_success_();
}

static void boot_latched(TestHW &hw, uint16_t addr, int32_t fallback, uint32_t timeout_sec) {
  store_grant();
  store_selection(make_selection({addr}));
  store_safeguards(one_record(addr, fallback, timeout_sec, true));
  hw.set_api_provisioned_for_test(true);
  hw.set_model("F750");
  hw.setup();
  hw.set_picker_unlocked(true);
  hw.record_bus_success_();
}

static std::vector<uint8_t> announcement(const char *model) {
  std::vector<uint8_t> f = {0x5C, 0x00, 0x20, 0x6D, 0x00, 0x00, 0x00, 0x00};
  for (const char *p = model; *p; p++) f.push_back((uint8_t) *p);
  f[4] = (uint8_t) (f.size() - 5);
  f.push_back(nibe::calc_crc_5c(f.data()));
  return f;
}

static const SafeguardStoredEntry *entry_for(const HeatWhisperSafeguards &r, uint16_t addr) {
  for (uint16_t i = 0; i < r.count; i++)
    if (r.entries[i].addr == addr) return &r.entries[i];
  return nullptr;
}

int main() {
  // 1. Access rules: unclaimed/locked/CSRF/get all reject; auth handler only.
  {
    reset_all();
    TestHW unclaimed;
    unclaimed.set_model("F750");
    unclaimed.setup();
    TestPicker p(&unclaimed);
    p.handler.setup();
    assert(p.base.authenticated_handlers == 1 && p.base.unauthenticated_handlers == 0);
    assert(p.post("/heatwhisper/safeguards/save", {{"safeguards", "47011:0:60"}}) == 403);
    assert(p.post("/heatwhisper/safeguards/reset", {{"addr", "47011"}}) == 403);

    reset_all();
    TestHW locked;
    locked.set_api_provisioned_for_test(true);
    locked.set_model("F750");
    locked.setup();
    TestPicker lp(&locked);
    assert(lp.post("/heatwhisper/safeguards/save", {{"safeguards", "47011:0:60"}}) == 403);
    assert(lp.post("/heatwhisper/safeguards/reset", {{"addr", "47011"}}) == 403);

    reset_all();
    TestHW control;
    boot_control(control, {47011});
    TestPicker cp(&control);
    assert(cp.post_headers("/heatwhisper/safeguards/save",
                           {{"safeguards", "47011:0:60"}}, {}) == 403);
    assert(cp.post_headers("/heatwhisper/safeguards/reset",
                           {{"addr", "47011"}}, {}) == 403);
    assert(cp.post_headers("/heatwhisper/safeguards/save",
                           {{"safeguards", "47011:0:60"}},
                           {{"X-HeatWhisper-Request", "0"}}) == 403);
    assert(cp.post_headers("/heatwhisper/safeguards/save",
                           {{"safeguards", "47011:0:60"}},
                           {{"X-HeatWhisper-Request", "1"},
                            {"Origin", "http://evil.example"},
                            {"Host", "heat-whisper.local"}}) == 403);
    assert(stored_safeguards().count == 0);

    AsyncWebServerRequest route;
    route.method_ = HTTP_GET;
    route.url_ = "/heatwhisper/safeguards/save";
    assert(!cp.handler.canHandle(&route));
    route.url_ = "/heatwhisper/safeguards/reset";
    assert(!cp.handler.canHandle(&route));
    route.method_ = HTTP_POST;
    route.url_ = "/heatwhisper/safeguards/save";
    assert(cp.handler.canHandle(&route));
    route.url_ = "/heatwhisper/safeguards/reset";
    assert(cp.handler.canHandle(&route));
  }

  // 2. Valid CSV saves raw fallback + converted timeout; empty deliberately clears.
  {
    reset_all();
    TestHW hw;
    boot_control(hw, {47011, 47041, 47370, 48132});
    TestPicker p(&hw);
    int sync_before = stub_preferences.sync_count;
    assert(p.post("/heatwhisper/safeguards/save",
                  {{"safeguards", "47011:-10:1,47041:4:60,47370:1:43200"}}) == 200);
    assert(p.last_body_ == "saved");
    assert(stub_preferences.sync_count > sync_before);
    HeatWhisperSafeguards rec = stored_safeguards();
    assert(rec.version == 1 && rec.count == 3);
    assert(std::strcmp(rec.model, "F750") == 0);
    const SafeguardStoredEntry *e11 = entry_for(rec, 47011);
    const SafeguardStoredEntry *e41 = entry_for(rec, 47041);
    const SafeguardStoredEntry *e70 = entry_for(rec, 47370);
    assert(e11 != nullptr && e11->fallback_raw == -10 && e11->timeout_sec == 60);
    assert(e41 != nullptr && e41->fallback_raw == 4 && e41->timeout_sec == 3600);
    assert(e70 != nullptr && e70->fallback_raw == 1 && e70->timeout_sec == 2592000);
    assert(e11->latched == 0 && e41->latched == 0 && e70->latched == 0);

    // Saved but not yet active until restart.
    std::string j = p.list_json();
    std::string r41 = json_row(j, "\"a\":47041");
    assert(r41.find("\"sg\":{\"fallback\":4,\"timeout\":3600,\"active\":0,"
                    "\"state\":\"waiting for readback\",\"remaining\":0,"
                    "\"latched\":0,\"reset\":0,\"persist_failed\":0}") != std::string::npos);

    // Missing form field is rejected, while explicit empty remains a clear-all.
    assert(p.post("/heatwhisper/safeguards/save", {}) == 400);
    assert(p.last_body_ == "missing safeguards");
    rec = stored_safeguards();
    assert(rec.version == 1 && rec.count == 3);
    assert(p.post("/heatwhisper/safeguards/save", {{"safeguards", ""}}) == 200);
    rec = stored_safeguards();
    assert(rec.version == 0 && rec.count == 0);
    j = p.list_json();
    assert(j.find("\"sg\":{") == std::string::npos);

    // Empty clears even without an active model (deliberate disable-all).
    reset_all();
    store_safeguards(one_record(47011, 0, 60));
    TestHW no_model;
    no_model.set_api_provisioned_for_test(true);
    no_model.set_picker_unlocked(true);
    no_model.setup();
    assert(!no_model.model_known());
    TestPicker np(&no_model);
    assert(np.post("/heatwhisper/safeguards/save", {{"safeguards", ""}}) == 200);
    assert(stored_safeguards().count == 0);
  }

  // 3. All invalid saves reject with no partial save.
  {
    reset_all();
    TestHW hw;
    boot_control(hw, {47011, 47041, 47370, 45171, 40004});
    TestPicker p(&hw);
    assert(p.post("/heatwhisper/safeguards/save", {{"safeguards", "47011:0:1"}}) == 200);
    auto assert_unchanged = [&]() {
      HeatWhisperSafeguards rec = stored_safeguards();
      assert(rec.version == 1 && rec.count == 1);
      assert(rec.entries[0].addr == 47011 && rec.entries[0].fallback_raw == 0);
      assert(rec.entries[0].timeout_sec == 60 && rec.entries[0].latched == 0);
    };
    auto reject = [&](const std::string &csv, int code, const char *label) {
      int got = p.post("/heatwhisper/safeguards/save", {{"safeguards", csv}});
      if (got != code) {
        std::printf("validation case %s: expected %d got %d (%s)\n",
                    label, code, got, p.last_body_.c_str());
      }
      assert(got == code);
      assert_unchanged();
    };
    reject("47370:1:", 400, "empty timeout");
    reject("47370:1:0", 400, "zero timeout");
    reject("47370:1:43201", 400, "overflow timeout");
    reject("47370:1", 400, "malformed token");
    reject("49999:0:60", 400, "unknown address");
    reject("47011:0:60,47011:1:60", 400, "duplicate address");
    reject("47041:3:60", 400, "invalid select option");
    reject("47011:11:60", 400, "out of range number");
    reject("47011:-11:60", 400, "out of range negative");
    reject("45171:0:60", 400, "unclamped number");
    reject("40004:0:60", 400, "read-only register");
    reject("48132:0:60", 400, "unselected register");
    reject("47011:5:60,47041:3:60", 400, "valid then invalid");

    stub_pref_save_fail_type = HW_SAFEGUARD_TYPE;
    assert(p.post("/heatwhisper/safeguards/save", {{"safeguards", "47011:5:60"}}) == 500);
    assert(p.last_body_ == "save failed");
    {
      std::string j = p.list_json();
      std::string r11 = json_row(j, "\"a\":47011");
      assert(r11.find("\"active\":0") != std::string::npos);
      assert(r11.find("\"persist_failed\":1") != std::string::npos);
    }
    stub_pref_save_fail_type = 0;
    assert_unchanged();

    // Selected read-only edge: the saved selection ro bit makes it ineligible.
    reset_all();
    TestHW ro_hw;
    store_grant();
    store_selection(make_selection({47011}, uint64_t{1} << 0));
    ro_hw.set_api_provisioned_for_test(true);
    ro_hw.set_model("F750");
    ro_hw.setup();
    ro_hw.set_picker_unlocked(true);
    TestPicker ro_p(&ro_hw);
    assert(ro_p.post("/heatwhisper/safeguards/save", {{"safeguards", "47011:0:60"}}) == 400);
    assert(stored_safeguards().count == 0);
  }

  // 4. Unknown model, reboot-required, and non-CONTROL states reject without saving.
  {
    reset_all();
    TestHW unknown;
    unknown.set_api_provisioned_for_test(true);
    unknown.set_picker_unlocked(true);
    unknown.setup();
    assert(!unknown.model_known());
    TestPicker up(&unknown);
    assert(up.post("/heatwhisper/safeguards/save", {{"safeguards", "47011:0:60"}}) == 409);
    assert(stored_safeguards().count == 0);

    reset_all();
    TestHW changed;
    boot_control(changed, {47011});
    auto f = announcement("F1345");
    changed.on_frame_(f.data(), (uint8_t) f.size());
    assert(changed.model_reboot_required());
    TestPicker chp(&changed);
    assert(chp.post("/heatwhisper/safeguards/save", {{"safeguards", "47011:0:60"}}) == 409);
    assert(stored_safeguards().count == 0);

    reset_all();
    TestHW claimed;
    claimed.set_api_provisioned_for_test(true);
    claimed.set_model("F750");
    claimed.setup();
    claimed.set_picker_unlocked(true);
    assert(claimed.security_mode() == SecurityMode::CLAIMED);
    TestPicker cp(&claimed);
    assert(cp.post("/heatwhisper/safeguards/save", {{"safeguards", "47011:0:60"}}) == 403);
    assert(stored_safeguards().count == 0);
  }

  // 5. JSON templates, select options, state, and remaining time.
  {
    reset_all();
    TestHW hw;
    boot_control(hw, {47011, 47041, 47370, 47371, 47387, 48132, 43005});
    TestPicker p(&hw);
    assert(p.post("/heatwhisper/safeguards/save",
                  {{"safeguards", "47011:0:1,47041:1:2,47370:1:3"}}) == 200);

    // Reboot so saved safeguards become active runtime entries.
    reset_app();
    TestHW active;
    boot_control(active, {47011, 47041, 47370, 47371, 47387, 48132, 43005});
    TestPicker ap(&active);
    assert(active.safeguards_.size() == 3);
    stub_millis = 1000;
    active.observe_safeguard_(47011, 0, 1000);       // fallback -> SAFE
    active.observe_safeguard_(47041, 1, 1000);       // fallback -> SAFE
    stub_millis = 11000;
    active.observe_safeguard_(47041, 0, 11000);      // override begins
    active.observe_safeguard_(47370, 0, 11000);      // first non-fallback -> LATCHED

    stub_millis = 21000;
    std::string j = ap.list_json();
    std::string r11 = json_row(j, "\"a\":47011");
    std::string r41 = json_row(j, "\"a\":47041");
    std::string r70 = json_row(j, "\"a\":47370");
    std::string r71 = json_row(j, "\"a\":47371");
    std::string r87 = json_row(j, "\"a\":47387");
    std::string r32 = json_row(j, "\"a\":48132");
    assert(r11.find("\"sg_template\":0") != std::string::npos);
    assert(r41.find("\"sg_template\":1") != std::string::npos);
    assert(r70.find("\"sg_template\":1") != std::string::npos);
    assert(r71.find("\"sg_template\":1") != std::string::npos);
    assert(r87.find("\"sg_template\":1") != std::string::npos);
    assert(r32.find("\"sg_template\":0") != std::string::npos);
    assert(json_row(j, "\"a\":43005").find("sg_template") == std::string::npos);
    size_t marker_count = 0;
    for (size_t k = j.find("\"sg_template\""); k != std::string::npos;
         k = j.find("\"sg_template\"", k + 1))
      marker_count++;
    assert(marker_count == 6);

    assert(r41.find("\"opts\":\"0:Eco;1:Normal;2:Luxury;4:Smart\"") != std::string::npos);
    assert(r32.find("\"opts\":\"0:Off;1:3h;2:6h;3:12h;4:One time\"") != std::string::npos);
    assert(r11.find("\"opts\"") == std::string::npos);

    assert(r11.find("\"sg\":{\"fallback\":0,\"timeout\":60,\"active\":1,"
                    "\"state\":\"safe\",\"remaining\":0,\"latched\":0,"
                    "\"reset\":0,\"persist_failed\":0}") != std::string::npos);
    assert(r41.find("\"sg\":{\"fallback\":1,\"timeout\":120,\"active\":1,"
                    "\"state\":\"override active\",\"remaining\":110,\"latched\":0,"
                    "\"reset\":0,\"persist_failed\":0}") != std::string::npos);
    assert(r70.find("\"sg\":{\"fallback\":1,\"timeout\":180,\"active\":1,"
                    "\"state\":\"latched: restore pending\",\"remaining\":0,"
                    "\"latched\":1,\"reset\":0,\"persist_failed\":0}") != std::string::npos);
  }

  // 5b. Editing an active safeguard awaits restart and never reports new config active.
  {
    reset_all();
    TestHW hw;
    boot_control(hw, {47011});
    TestPicker p(&hw);
    assert(p.post("/heatwhisper/safeguards/save", {{"safeguards", "47011:0:1"}}) == 200);
    reset_app();
    TestHW active;
    boot_control(active, {47011});
    TestPicker ap(&active);
    assert(active.safeguards_.size() == 1);
    active.observe_safeguard_(47011, 0, stub_millis);
    {
      std::string j = ap.list_json();
      std::string r11 = json_row(j, "\"a\":47011");
      assert(r11.find("\"sg\":{\"fallback\":0,\"timeout\":60,\"active\":1,"
                      "\"state\":\"safe\",\"remaining\":0,\"latched\":0,"
                      "\"reset\":0,\"persist_failed\":0}") != std::string::npos);
    }
    assert(ap.post("/heatwhisper/safeguards/save", {{"safeguards", "47011:5:2"}}) == 200);
    HeatWhisperSafeguards rec = stored_safeguards();
    const SafeguardStoredEntry *e11 = entry_for(rec, 47011);
    assert(e11 != nullptr && e11->fallback_raw == 5 && e11->timeout_sec == 120);
    assert(active.safeguards_.size() == 1);
    assert(active.safeguards_[0].fallback_raw == 0);
    assert(active.safeguards_[0].timeout_sec == 60);
    {
      std::string j = ap.list_json();
      std::string r11 = json_row(j, "\"a\":47011");
      assert(r11.find("\"sg\":{\"fallback\":5,\"timeout\":120,\"active\":0,"
                      "\"state\":\"waiting for readback\",\"remaining\":0,"
                      "\"latched\":0,\"reset\":0,\"persist_failed\":0}") != std::string::npos);
      assert(r11.find("\"active\":1") == std::string::npos);
    }
    reset_app();
    TestHW restarted;
    boot_control(restarted, {47011});
    TestPicker rp(&restarted);
    {
      std::string j = rp.list_json();
      std::string r11 = json_row(j, "\"a\":47011");
      assert(r11.find("\"sg\":{\"fallback\":5,\"timeout\":120,\"active\":1,"
                      "\"state\":\"waiting for readback\",\"remaining\":0,"
                      "\"latched\":0,\"reset\":0,\"persist_failed\":0}") != std::string::npos);
    }

    // Edit while actively latched preserves persisted latch but awaits restart.
    reset_all();
    TestHW lhw;
    boot_latched(lhw, 47011, 0, 60);
    TestPicker lp(&lhw);
    lhw.observe_safeguard_(47011, 5, stub_millis);
    assert(lp.post("/heatwhisper/safeguards/save", {{"safeguards", "47011:5:2"}}) == 200);
    {
      std::string j = lp.list_json();
      std::string r11 = json_row(j, "\"a\":47011");
      assert(r11.find("\"active\":0") != std::string::npos);
      assert(r11.find("\"latched\":1,\"reset\":0") != std::string::npos);
      assert(r11.find("\"active\":1") == std::string::npos);
    }
  }

  // 6. Reset route maps every recovery result truthfully.
  {
    // Missing CSRF / bad addr validation.
    reset_all();
    TestHW hw;
    boot_control(hw, {47011});
    TestPicker p(&hw);
    assert(p.post("/heatwhisper/safeguards/reset", {}) == 400);
    assert(p.post("/heatwhisper/safeguards/reset", {{"addr", ""}}) == 400);
    assert(p.post("/heatwhisper/safeguards/reset", {{"addr", "abc"}}) == 400);
    assert(p.post("/heatwhisper/safeguards/reset", {{"addr", "0"}}) == 400);
    assert(p.post("/heatwhisper/safeguards/reset", {{"addr", "65536"}}) == 400);
    assert(p.post_headers("/heatwhisper/safeguards/reset",
                          {{"addr", "47011"}}, {}) == 403);

    // NOT_LATCHED -> 409.
    reset_all();
    TestHW not_latched;
    boot_control(not_latched, {47011});
    TestPicker nlp(&not_latched);
    assert(nlp.post("/heatwhisper/safeguards/reset", {{"addr", "47011"}}) == 409);
    assert(nlp.last_body_ != "reset" && nlp.last_body_ != "retry queued");

    // NOT_READY (latched, no authoritative observation) -> 409.
    reset_all();
    TestHW not_ready;
    boot_latched(not_ready, 47011, 0, 60);
    TestPicker nrp(&not_ready);
    assert(nrp.post("/heatwhisper/safeguards/reset", {{"addr", "47011"}}) == 409);
    assert(nrp.last_body_ != "reset" && nrp.last_body_ != "retry queued");

    // BUSY (latched non-fallback, restoration idle) -> 409.
    reset_all();
    TestHW busy;
    boot_latched(busy, 47011, 0, 60);
    busy.observe_safeguard_(47011, 5, stub_millis);
    TestPicker bp(&busy);
    assert(bp.post("/heatwhisper/safeguards/reset", {{"addr", "47011"}}) == 409);
    assert(bp.last_body_ != "reset" && bp.last_body_ != "retry queued");

    // UNAUTHORIZED (latched safe readback but CONTROL revoked) -> 403.
    reset_all();
    TestHW unauth;
    boot_latched(unauth, 47011, 0, 60);
    unauth.observe_safeguard_(47011, 0, stub_millis);
    unauth.revoke_control_grant();
    TestPicker up(&unauth);
    assert(up.post("/heatwhisper/safeguards/reset", {{"addr", "47011"}}) == 403);
    assert(up.last_body_ != "reset" && up.last_body_ != "retry queued");

    // SAVE_FAILED -> 500, latch intact.
    reset_all();
    TestHW save_failed;
    boot_latched(save_failed, 47011, 0, 60);
    save_failed.observe_safeguard_(47011, 0, stub_millis);
    TestPicker sfp(&save_failed);
    stub_pref_save_fail_type = HW_SAFEGUARD_TYPE;
    assert(sfp.post("/heatwhisper/safeguards/reset", {{"addr", "47011"}}) == 500);
    assert(sfp.last_body_ == "save failed");
    stub_pref_save_fail_type = 0;
    assert(stored_safeguards().entries[0].latched == 1);
    PickerSnapshot snap;
    save_failed.snapshot_for_picker(&snap);
    assert(snap.safeguard_count == 1 && snap.safeguards[0].latched);

    // RESET -> 200 "reset", persisted clear, second call NOT_LATCHED.
    reset_all();
    TestHW reset_hw;
    boot_latched(reset_hw, 47011, 0, 60);
    reset_hw.observe_safeguard_(47011, 0, stub_millis);
    TestPicker rp(&reset_hw);
    {
      std::string j = rp.list_json();
      std::string r11 = json_row(j, "\"a\":47011");
      assert(r11.find("\"active\":1") != std::string::npos);
      assert(r11.find("\"state\":\"latched: reset available\"") != std::string::npos);
      assert(r11.find("\"latched\":1,\"reset\":1") != std::string::npos);
    }
    assert(rp.post("/heatwhisper/safeguards/reset", {{"addr", "47011"}}) == 200);
    assert(rp.last_body_ == "reset");
    assert(stored_safeguards().entries[0].latched == 0);
    reset_hw.snapshot_for_picker(&snap);
    assert(!snap.safeguards[0].latched);
    assert(rp.post("/heatwhisper/safeguards/reset", {{"addr", "47011"}}) == 409);
    assert(rp.last_body_ != "reset" && rp.last_body_ != "retry queued");

    // RETRY_QUEUED -> 200 "retry queued" only for latched non-fallback FAILED.
    reset_all();
    TestHW retry_hw;
    boot_latched(retry_hw, 47011, 0, 60);
    retry_hw.observe_safeguard_(47011, 5, stub_millis);
    assert(retry_hw.safeguards_.size() == 1);
    retry_hw.safeguards_[0].restore = RestorePhase::FAILED;
    TestPicker retry_p(&retry_hw);
    assert(retry_p.post("/heatwhisper/safeguards/reset", {{"addr", "47011"}}) == 200);
    assert(retry_p.last_body_ == "retry queued");
    assert(retry_hw.writes_.size() == 1);
    assert(retry_hw.writes_.front().addr == 47011 && retry_hw.writes_.front().raw == 0);
    assert(stored_safeguards().entries[0].latched == 1);
  }

  printf("safeguard picker harness ok\n");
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
            ["g++", "-std=c++17", "-Wall", "-Werror", "-DUSE_NETWORK",
             src, *COMPONENT_CPP_PATHS, "-o", exe, f"-I{td}", f"-I{COMP}"],
            capture_output=True, text=True)
        assert proc.returncode == 0, f"compile failed:\n{proc.stderr}"
        proc = subprocess.run([exe], capture_output=True, text=True)
        assert proc.returncode == 0, f"harness failed:\n{proc.stdout}\n{proc.stderr}"
        assert "safeguard picker harness ok" in proc.stdout


def test_safeguard_picker_http_contract():
    _compile_and_run()


def test_safeguard_picker_escapes_custom_select_options():
    from components.heatwhisper.registers import generate_catalog_header
    models = {
        "F750": [
            {"register": "47041", "factor": "1", "size": "u8", "mode": "R/W",
             "titel": "Mode", "unit": "", "min": "0", "max": "4"},
        ],
    }
    hints = {
        "47041": {"type": "select", "options": [[0, r'Eco"\q'], [1, "Normal"]]},
    }
    cat = generate_catalog_header(models, hints)
    stubs = dict(STUBS)
    stubs["catalog.h"] = cat
    harness = r"""
#include "heatwhisper.h"
#include "picker.h"
#include <cassert>
#include <cstdio>
#include <cstring>
using namespace esphome;
using namespace esphome::heatwhisper;

int main() {
  stub_pref_store().clear();
  stub_millis = 0;
  App.sensors.clear(); App.numbers.clear(); App.switches.clear(); App.selects.clear();
  App.buttons.clear(); App.text_sensors.clear(); App.text_sensor_entities.clear();
  App.text_sensor_fields.clear(); App.button_titles.clear(); App.button_fields.clear();
  App.text_sensor_hashes.clear(); App.button_hashes.clear();
  ControlGrant g{};
  g.version = kControlGrantVersion;
  g.protocol = 0;
  std::strncpy(g.confirmed_model, "F750", sizeof(g.confirmed_model) - 1);
  global_preferences->make_preference<ControlGrant>(HW_GRANT_TYPE, true).save(&g);
  HeatWhisperSelection s{};
  s.version = 2;
  s.count = 1;
  s.addrs[0] = 47041;
  global_preferences->make_preference<HeatWhisperSelection>(HW_SEL_V2_TYPE, true).save(&s);
  HeatWhisperComponent hw;
  hw.set_api_provisioned_for_test(true);
  hw.set_model("F750");
  hw.setup();
  web_server_base::WebServerBase base;
  HeatWhisperPickerHandler handler(&base, &hw);
  AsyncWebServerRequest req;
  req.url_ = "/heatwhisper/registers";
  req.args_["format"] = "json";
  handler.handleRequest(&req);
  assert(req.last_code_ == 200);
  const char *needle = "\"opts\":\"0:Eco\\\"\\\\q;1:Normal\"";
  if (req.last_body_.find(needle) == std::string::npos) {
    std::printf("missing escaped opts in %s\n", req.last_body_.c_str());
    return 1;
  }

  // Template-only address (absent from active model metadata) fails in handler
  // address validation rather than passing through as an invalid fallback.
  hw.set_picker_unlocked(true);
  AsyncWebServerRequest save;
  save.method_ = HTTP_POST;
  save.url_ = "/heatwhisper/safeguards/save";
  save.args_["safeguards"] = "47011:0:1";
  save.headers_["X-HeatWhisper-Request"] = "1";
  handler.handleRequest(&save);
  assert(save.last_code_ == 400);
  if (save.last_body_.find("unknown register 47011") == std::string::npos ||
      save.last_body_.find("invalid fallback") != std::string::npos) {
    std::printf("unexpected template-only rejection: %s\n", save.last_body_.c_str());
    return 1;
  }
  printf("custom select escape harness ok\n");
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
            fh.write(harness)
        comp_cpps = [os.path.join(comp_td, name)
                     for name in ("heatwhisper.cpp", "safeguard.cpp", "nibe_bus.cpp",
                                  "picker_handler.cpp", "ota_upload.cpp")]
        proc = subprocess.run(
            ["g++", "-std=c++17", "-Wall", "-Werror", "-DUSE_NETWORK",
             src, *comp_cpps, "-o", exe, f"-I{td}", f"-I{comp_td}"],
            capture_output=True, text=True)
        assert proc.returncode == 0, f"compile failed:\n{proc.stderr}"
        proc = subprocess.run([exe], capture_output=True, text=True)
        assert proc.returncode == 0, f"harness failed:\n{proc.stdout}\n{proc.stderr}"
        assert "custom select escape harness ok" in proc.stdout


def test_safeguard_picker_source_contracts():
    hdr = open(HDR).read()
    picker = open(PICKER_CPP).read()
    assert "SAVE_SAFEGUARDS" in hdr and "RESET_SAFEGUARD" in hdr
    cmd = hdr.split("struct PickerCommand")[1].split("class HeatWhisperComponent")[0]
    assert "SafeguardConfig" in cmd and "safeguard_count" in cmd and "safeguard_addr" in cmd

    can = picker.split("HeatWhisperPickerHandler::canHandle")[1].split("static bool req_header_value_")[0]
    assert "/heatwhisper/safeguards/save" in can
    assert "/heatwhisper/safeguards/reset" in can

    save = picker.split("HeatWhisperPickerHandler::handle_safeguards_save_")[1] \
                .split("HeatWhisperPickerHandler::handle_safeguard_reset_")[0]
    assert "require_post_access_(request, true)" in save
    assert 'hasArg("safeguards")' in save
    assert "parse_safeguards_csv" in save
    assert "dispatch_cmd_" in save
    assert "save_safeguards" not in save
    reset = picker.split("HeatWhisperPickerHandler::handle_safeguard_reset_")[1] \
                 .split("HeatWhisperPickerHandler::handle_save_")[0]
    assert "require_post_access_(request, true)" in reset
    assert "dispatch_cmd_" in reset
    assert "safeguard_recovery_action" not in reset

    execute = picker.split("HeatWhisperComponent::execute_picker_command_")[1] \
                   .split("HeatWhisperComponent::dispatch_picker_command")[0]
    assert "PickerCommand::SAVE_SAFEGUARDS" in execute
    assert "PickerCommand::RESET_SAFEGUARD" in execute
    assert "save_safeguards" in execute
    assert "safeguard_recovery_action" in execute
    assert "SafeguardRecoveryResult::RESET" in execute
    assert "SafeguardRecoveryResult::RETRY_QUEUED" in execute
    assert "SafeguardRecoveryResult::BUSY" in execute
    assert "SafeguardRecoveryResult::NOT_READY" in execute
    assert "SafeguardRecoveryResult::UNAUTHORIZED" in execute
    assert "SafeguardRecoveryResult::SAVE_FAILED" in execute

    lj = picker.split("HeatWhisperPickerHandler::list_json_")[1] \
               .split("HeatWhisperPickerHandler::handle_safeguards_save_")[0]
    for needle in ("safeguard_template_for", "safeguard_status_text", "sg_template",
                   "picker_esc_(pending_, opts)"):
        assert needle in lj, f"missing JSON safeguard contract: {needle}"



def test_safeguard_picker_ui_contract():
    html = open(os.path.join(COMP, "picker.html"), encoding="utf-8").read()
    script = html.split("<script>", 1)[1]

    # Separate accessible Safeguards card.
    assert 'id="sgcard"' in html and "Register Safeguards" in html
    assert 'id="sgsave"' in html and '<button id="sgsave"' in html
    assert 'type="button"' in html.split('id="sgsave"')[1].split(">")[0]
    for needle in ('aria-live="polite"', 'id="sgmsg"', 'id="sgnote"',
                   'id="sglist"', 'id="sgdirty"'):
        assert needle in html, f"missing accessible safeguards element: {needle}"
    for needle in (
        "Only fallback readbacks reset the timer; repeated unsafe values never extend it.",
        "Expiry blocks all external writes.",
        "Restart does not clear a latch.",
        "Boot with an unknown non-fallback value latches.",
        "Safeguards never change selection, CONTROL, or Read-only.",
    ):
        assert needle in html, f"missing safeguard copy: {needle}"

    # Controls: labelled fallback/timeout editors, required empty-by-default
    # timeout in minutes, accessible status, buttons typed and busy-gated.
    assert 'name="sg_timeout"' in script and 'min="1"' in script
    assert 'max="43200"' in script and 'step="1"' in script and ' required ' in script
    assert 'aria-label="Fallback for ' in script
    assert 'aria-label="Timeout in minutes for ' in script
    assert '>Fallback ' in script and 'Timeout (min)' in script
    assert "sg_timeout" in script and "sg-fb" in script and "sg-to" in script
    assert '<button type="button" class="sg-rm">Remove</button>' in script
    assert '<button type="button" class="sg-rc">Recover</button>' in script
    assert 'role="status" aria-live="polite"' in script
    assert "/heatwhisper/safeguards/save" in script
    assert "/heatwhisper/safeguards/reset" in script
    assert "safeguards='+encodeURIComponent" in script

    # Template activation prefills only fallback, and never overwrites a
    # saved custom fallback on an existing template row.
    prefill = script.split("function sgPrefill", 1)[1].split("function ", 1)[0]
    assert "sg_template" in prefill
    assert "timeout" not in prefill and "sg_timeout" not in prefill
    change = script.split("SGL.onchange=", 1)[1].split("SGL.oninput=", 1)[0]
    assert "sg_template!==undefined" in change and "!r.sg" in change
    assert "fbRaw(row,r)===null" in change

    # Number conversion by factor, escaped raw select values, switch 0/1.
    fbraw = script.split("function fbRaw", 1)[1].split("function ", 1)[0]
    assert "r.f||1" in fbraw and "checked?1:0" in fbraw and "Math.round(v*f)" in fbraw
    assert "fmtN(" in script
    assert "split(';')" in script and "<select class=\"sg-fb\"" in script
    assert "escAttr(o[0])" in script
    attr = script.split("function escAttr", 1)[1].split("function ", 2)[0]
    assert "&quot;" in attr
    assert "r.kind==='switch'" in script and "0/1" in script

    # Eligibility uses saved selection, not unsaved register edits, and
    # excludes unclamped numbers the backend rejects.
    elig = script.split("function sgEligible", 1)[1].split("function ", 1)[0]
    assert "savedSnap" in elig and "r.tier" in elig and "!r.uncl" in elig
    assert "r.en" not in elig and "r.ro" not in elig
    render = script.split("function renderSg", 1)[1].split("function ", 1)[0]
    assert "sgEligible(r)" in render

    # active:0 saved-awaiting-restart rendering and remaining seconds.
    state = script.split("function sgStateText", 1)[1].split("function ", 1)[0]
    assert "g.remaining" in state and "' (restart)'" in state
    assert "!g.active" in state and "g.persist_failed" in state
    assert "sgStateText(" in render

    # Recover only for latched/recovery-relevant rows, never active safe rows.
    can = script.split("function sgCanRecover", 1)[1].split("function ", 1)[0]
    assert "g.latched" in can and "g.reset" in can
    assert "canRecover" in render
    assert "' <button type=\"button\" class=\"sg-rc\">Recover</button>':''" in render

    # Dirty tracking and refresh preservation independent of register edits.
    assert "sgDirty" in script and "Unsaved safeguard changes" in script
    assert "Save/restart the register selection first." in script
    assert "setInterval" not in html
    apply = script.split("function applyStatus", 1)[1].split("function ", 1)[0]
    assert "preserveEdits&&sgDirty" in apply and "updateSgStatus()" in apply
    update = script.split("function updateSgStatus", 1)[1].split("function ", 1)[0]
    assert "sg-state" in update and "textContent" in update
    assert ".value=" not in update and ".checked=" not in update

    # Safeguard controls never toggle register selection or Read-only.
    assert ".en=" not in change and ".ro=" not in change
    assert ".en=" not in render and ".ro=" not in render

    # Selection save confirms before discarding dirty safeguard edits.
    save_sel = script.split("S.onclick=", 1)[1].split("Q.oninput", 1)[0]
    assert "if(sgDirty&&!confirm(" in save_sel
    assert "unsaved safeguard changes" in save_sel

    # Latched removal and truthful read-only pruning confirmations.
    save_sg = script.split("function saveSg", 1)[1].split("function ", 1)[0]
    assert "latched" in save_sg and "confirm(" in save_sg
    assert "Removing latched safeguard" in save_sg
    assert "latched" in save_sel and "pruned" in save_sel
    assert "if(latched.length)" in save_sel
    assert "Latched safeguards lose their latch" in save_sel
    assert "external writes resume after restart" in save_sel
    assert "const lat=" not in save_sel

    # Successful save re-enables controls immediately even if refresh fails.
    ok_path = save_sg.split("if(r.ok){", 1)[1].split("}else", 1)[0]
    assert "sgBusy=false;sgGate();" in ok_path
    assert ok_path.index("sgGate()") < ok_path.index("loadStatus(true)")

    # Specific validation errors and complete desired CSV.
    csv = script.split("function sgCsv", 1)[1].split("function ", 1)[0]
    assert "Missing fallback for " in csv
    assert "Missing timeout for " in csv
    assert "Timeout must be 1..43200 whole minutes for " in csv
    assert "join(',')" in csv and "SGL.querySelectorAll('.sg-row')" in csv
    assert "g.errors" in save_sg

    # Reset/retry reports returned text and refreshes status; busy gates buttons.
    reset = script.split("function resetSg", 1)[1].split("function ", 1)[0]
    assert "'reset'" in reset and "'retry queued'" in reset
    assert "loadStatus(true)" in reset
    assert "sgBusy=true" in save_sg and "sgBusy=false" in save_sg
    assert "sgBusy=true" in reset and "sgBusy=false" in reset
    assert "sgBusy" in script and "disabled=!can" in script


def test_safeguard_picker_timeout_csv_sends_whole_minutes():
    html = open(os.path.join(COMP, "picker.html"), encoding="utf-8").read()
    script = html.split("<script>", 1)[1]
    csv = script.split("function sgCsv", 1)[1].split("function ", 1)[0]
    # Backend parse_safeguards_csv treats the third field as whole minutes and
    # multiplies by 60 once; the UI must send minutes unchanged.
    assert "*60" not in csv
    assert "out.push(a+':'+raw+':'+minutes)" in csv
