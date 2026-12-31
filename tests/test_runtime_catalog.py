# tests/test_runtime_catalog.py — Task 2: runtime active-model lookup.
# Host-compiled harness (real heatwhisper.cpp + catalog.h against minimal
# ESPHome stubs, USE_NETWORK on so the picker is compiled and exercised too)
# plus source contracts. Single translation unit so the static catalog arrays
# are the same objects the component points at (pointer-equality assertions).
import os
import subprocess
import tempfile

REPO = os.path.join(os.path.dirname(__file__), "..")
COMP = os.path.join(REPO, "components", "heatwhisper")
HDR = os.path.join(COMP, "heatwhisper.h")
CPP = os.path.join(COMP, "heatwhisper.cpp")
PICKER_CPP = os.path.join(COMP, "picker_handler.cpp")
COMPONENT_CPPS = ("heatwhisper.cpp", "safeguard.cpp", "nibe_bus.cpp", "picker_handler.cpp", "ota_upload.cpp")
COMPONENT_CPP_PATHS = [os.path.join(COMP, name) for name in COMPONENT_CPPS]

# Minimal ESPHome stubs: just enough surface to compile heatwhisper.cpp on the
# host. Preferences load nothing / save ok; App.register_* record titles;
# millis() is harness-controlled for stale-bus and loop timing.
STUBS = {
    "esphome/core/defines.h": "#pragma once\n#define ESPHOME_F(x) x\n",
    "esphome/core/component.h": """\
#pragma once
namespace esphome {
namespace setup_priority {
inline constexpr float AFTER_WIFI = 200.0f;
}
class Component {
 public:
  virtual ~Component() = default;
  virtual void setup() {}
  virtual void loop() {}
  virtual float get_setup_priority() const { return 0.0f; }
};
}  // namespace esphome
""",
    "esphome/core/log.h": """\
#pragma once
namespace esphome {
// Evaluates (and discards) log args so -Wall sees them used; no format check.
template <typename... Args>
inline void stub_log(Args &&...args) { ((void) args, ...); }
}  // namespace esphome
#define ESP_LOGI(tag, ...) ::esphome::stub_log(__VA_ARGS__)
#define ESP_LOGW(tag, ...) ::esphome::stub_log(__VA_ARGS__)
#define ESP_LOGD(tag, ...) ::esphome::stub_log(__VA_ARGS__)
#define ESP_LOGE(tag, ...) ::esphome::stub_log(__VA_ARGS__)
#define ESP_LOGV(tag, ...) ::esphome::stub_log(__VA_ARGS__)
""",
    "esphome/core/hal.h": """\
#pragma once
#include <cstdint>
namespace esphome {
inline uint32_t stub_millis = 0;
inline uint32_t millis() { return stub_millis; }
inline void delayMicroseconds(uint32_t) {}
class GPIOPin {
 public:
  virtual ~GPIOPin() = default;
  virtual void setup() {}
  virtual void digital_write(bool) {}
};
}  // namespace esphome
""",
    "esphome/core/helpers.h": """\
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
 private:
  std::vector<T> v_;
};
inline uint32_t fnv1_hash_object_id(const char *str, size_t len) {
  uint32_t h = 2166136261UL;
  for (size_t i = 0; i < len; i++) { h ^= (uint8_t) str[i]; h *= 16777619UL; }
  return h;
}
}  // namespace esphome
""",
    "esphome/core/preferences.h": """\
#pragma once
#include <cstdint>
namespace esphome {
class ESPPreferenceObject {
 public:
  template <typename T> bool load(T *) { return false; }
  template <typename T> bool save(const T *) { return true; }
};
class ESPPreferences {
 public:
  template <typename T> ESPPreferenceObject make_preference(uint32_t, bool) { return {}; }
  bool sync() { return true; }
};
inline ESPPreferences stub_preferences;
inline ESPPreferences *global_preferences = &stub_preferences;
}  // namespace esphome
""",
    "esphome/components/uart/uart.h": """\
#pragma once
#include <cstddef>
#include <cstdint>
#include "esphome/core/hal.h"
namespace esphome {
namespace uart {
class UARTDevice {
 public:
  virtual ~UARTDevice() = default;
  void write_array(const uint8_t *, size_t) {}
  void flush() {}
  int available() { return 0; }
  bool read_byte(uint8_t *) { return false; }
};
}  // namespace uart
}  // namespace esphome
""",
    "esphome/components/sensor/sensor.h": """\
#pragma once
#include <cmath>
#include <cstdint>
#include <vector>
namespace esphome {
namespace sensor {
enum StateClass : uint8_t { STATE_CLASS_NONE = 0, STATE_CLASS_MEASUREMENT = 1, STATE_CLASS_TOTAL_INCREASING = 2 };
class Filter;
class Sensor {
 public:
  virtual ~Sensor() = default;
  float state{NAN};
  int publish_count{0};
  void publish_state(float value) { state = value; publish_count++; }
  void internal_send_state_to_frontend(float value) { state = value; }
  void set_accuracy_decimals(uint8_t) {}
  void set_state_class(StateClass) {}
  void set_filters(std::vector<Filter *>) {}
};
}  // namespace sensor
}  // namespace esphome
""",
    "esphome/components/text_sensor/text_sensor.h": """\
#pragma once
#include <string>
namespace esphome {
namespace text_sensor {
class TextSensor {
 public:
  virtual ~TextSensor() = default;
  std::string state;
  int publish_count{0};
  void publish_state(const std::string &value) { state = value; publish_count++; }
  void publish_state(const char *value) { state = value ? value : ""; publish_count++; }
};
}  // namespace text_sensor
}  // namespace esphome
""",
    "esphome/components/sensor/filter.h": """\
#pragma once
#include "esphome/components/sensor/sensor.h"
namespace esphome {
namespace sensor {
class Filter {
 public:
  virtual ~Filter() = default;
};
class DeltaFilter : public Filter {
 public:
  DeltaFilter(float, float, float, float) {}
};
class ThrottleFilter : public Filter {
 public:
  explicit ThrottleFilter(uint32_t) {}
};
class ThrottleWithPriorityNanFilter : public Filter {
 public:
  explicit ThrottleWithPriorityNanFilter(uint32_t) {}
};
class HeartbeatFilter : public Filter {
 public:
  explicit HeartbeatFilter(uint32_t) {}
};
}  // namespace sensor
}  // namespace esphome
""",
    "esphome/components/number/number.h": """\
#pragma once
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
  void publish_state(float) {}
  virtual void control(float) {}
};
}  // namespace number
}  // namespace esphome
""",
    "esphome/components/select/select.h": """\
#pragma once
#include <cstddef>
#include <optional>
#include <string>
#include "esphome/core/helpers.h"
namespace esphome {
namespace select {
class SelectTraits {
 public:
  void set_options(const FixedVector<const char *> &) {}
};
class Select {
 public:
  virtual ~Select() = default;
  SelectTraits traits;
  void publish_state(size_t) {}
  void publish_state(const std::string &) {}
  std::optional<size_t> index_of(const std::string &) { return std::nullopt; }
  virtual void control(const std::string &) {}
};
}  // namespace select
}  // namespace esphome
""",
    "esphome/components/switch/switch.h": """\
#pragma once
namespace esphome {
namespace switch_ {
class Switch {
 public:
  virtual ~Switch() = default;
  void publish_state(bool) {}
  virtual void write_state(bool) {}
};
}  // namespace switch_
}  // namespace esphome
""",
    "esphome/components/button/button.h": """\
#pragma once
#include <cstdint>
enum EntityCategory : uint8_t { ENTITY_CATEGORY_NONE = 0, ENTITY_CATEGORY_CONFIG = 1, ENTITY_CATEGORY_DIAGNOSTIC = 2 };
static constexpr uint8_t ENTITY_FIELD_ENTITY_CATEGORY_SHIFT = 26;
namespace esphome::button {
class Button {
  public:
    virtual ~Button() = default;
    void press() { press_action(); }
  protected:
    virtual void press_action() = 0;
};
}  // namespace esphome::button
""",
    "esphome/core/application.h": """\
#pragma once
#include <cstdint>
#include <string>
#include <vector>
#include "esphome/components/sensor/sensor.h"
#include "esphome/components/number/number.h"
#include "esphome/components/select/select.h"
#include "esphome/components/switch/switch.h"
#include "esphome/components/text_sensor/text_sensor.h"
#include "esphome/components/button/button.h"
namespace esphome {
class Application {
 public:
  std::vector<std::string> sensors, numbers, switches, selects, text_sensors, button_titles;
  std::vector<text_sensor::TextSensor *> text_sensor_entities;
  std::vector<uint32_t> text_sensor_fields, button_fields, text_sensor_hashes, button_hashes;
  std::vector<button::Button *> buttons;
  int reboot_count{0};
  void register_sensor(sensor::Sensor *, const char *title, uint32_t, uint32_t) { sensors.push_back(title); }
  void register_number(number::Number *, const char *title, uint32_t, uint32_t) { numbers.push_back(title); }
  void register_switch(switch_::Switch *, const char *title, uint32_t, uint32_t) { switches.push_back(title); }
  void register_select(select::Select *, const char *title, uint32_t, uint32_t) { selects.push_back(title); }
  void register_text_sensor(text_sensor::TextSensor *entity, const char *title, uint32_t hash, uint32_t fields) {
    text_sensors.push_back(title); text_sensor_entities.push_back(entity);
    text_sensor_fields.push_back(fields); text_sensor_hashes.push_back(hash);
  }
  void register_button(button::Button *button, const char *title, uint32_t hash, uint32_t fields) {
    buttons.push_back(button); button_titles.push_back(title);
    button_fields.push_back(fields); button_hashes.push_back(hash);
  }
  void safe_reboot() { reboot_count++; }
  void wake_loop_threadsafe() {}
};
inline Application App;
}  // namespace esphome
""",
    "esphome/components/web_server_base/web_server_base.h": """\
#pragma once
#include <cctype>
#include <cstddef>
#include <cstdint>
#include <functional>
#include <map>
#include <string>
#include "esphome/core/component.h"
namespace esphome {
enum { HTTP_GET = 1, HTTP_POST = 2 };
class AsyncWebServerResponse {
 public:
  void addHeader(const char *name, const char *value) { headers_[name] = value; }
  int code_{200};
  std::string content_type_;
  std::string body_;
  std::map<std::string, std::string> headers_;
  std::function<size_t(uint8_t *, size_t, size_t)> filler_;
};
class AsyncWebServerRequest {
 public:
  int method() const { return method_; }
  const std::string &url() const { return url_; }
  bool hasArg(const std::string &n) const { return args_.count(n) != 0; }
  std::string arg(const std::string &n) const {
    auto it = args_.find(n);
    return it != args_.end() ? it->second : std::string();
  }
  bool hasHeader(const char *name) const { return find_header_(name) != nullptr; }
  std::string header(const char *name) const {
    const std::string *v = find_header_(name);
    return v != nullptr ? *v : std::string();
  }
  AsyncWebServerResponse *beginResponse(int code, const char *ct, const uint8_t *data, size_t len) {
    auto *r = new AsyncWebServerResponse();
    r->code_ = code;
    r->content_type_ = ct ? ct : "";
    if (data && len) r->body_.assign(reinterpret_cast<const char *>(data), len);
    return r;
  }
  AsyncWebServerResponse *beginResponse(int code, const char *ct, const char *body) {
    auto *r = new AsyncWebServerResponse();
    r->code_ = code;
    r->content_type_ = ct ? ct : "";
    if (body) r->body_ = body;
    return r;
  }
  AsyncWebServerResponse *beginChunkedResponse(
      const char *ct, std::function<size_t(uint8_t *, size_t, size_t)> cb) {
    auto *r = new AsyncWebServerResponse();
    r->code_ = 200;
    r->content_type_ = ct ? ct : "";
    r->filler_ = std::move(cb);
    return r;
  }
  void send(AsyncWebServerResponse *resp) {
    last_code_ = resp->code_;
    last_content_type_ = resp->content_type_;
    last_headers_ = resp->headers_;
    last_body_.clear();
    last_chunk_count_ = 0;
    last_max_chunk_ = 0;
    if (resp->filler_) {
      uint8_t buf[1024];
      size_t off = 0;
      for (;;) {
        size_t got = resp->filler_(buf, sizeof(buf), off);
        if (got == 0) break;
        last_chunk_count_++;
        if (got > last_max_chunk_) last_max_chunk_ = got;
        last_body_.append(reinterpret_cast<const char *>(buf), got);
        off += got;
      }
    } else {
      last_body_ = resp->body_;
    }
    delete resp;
  }
  void send(int code, const char *ct, const char *body) {
    last_code_ = code;
    last_content_type_ = ct ? ct : "";
    last_headers_.clear();
    last_chunk_count_ = 0;
    last_max_chunk_ = 0;
    last_body_ = body ? body : "";
  }
  int method_ = HTTP_GET;
  std::string url_;
  std::map<std::string, std::string> args_;
  std::map<std::string, std::string> headers_;
  int last_code_ = 0;
  std::string last_content_type_;
  std::map<std::string, std::string> last_headers_;
  std::string last_body_;
  size_t last_chunk_count_ = 0;
  size_t last_max_chunk_ = 0;
 private:
  static bool ieq_(const std::string &a, const char *b) {
    size_t i = 0;
    for (; b[i] && i < a.size(); i++) {
      if (std::tolower((unsigned char) a[i]) != std::tolower((unsigned char) b[i])) return false;
    }
    return i == a.size() && b[i] == '\\0';
  }
  const std::string *find_header_(const char *name) const {
    if (!name) return nullptr;
    for (const auto &kv : headers_) {
      if (ieq_(kv.first, name)) return &kv.second;
    }
    return nullptr;
  }
};
class AsyncWebHandler {
 public:
  virtual ~AsyncWebHandler() = default;
  virtual bool canHandle(AsyncWebServerRequest *request) const = 0;
  virtual void handleRequest(AsyncWebServerRequest *request) = 0;
  virtual void handleBody(AsyncWebServerRequest *, uint8_t *, size_t, size_t, size_t) {}
  virtual bool isRequestHandlerTrivial() const { return true; }
};
namespace web_server_base {
class WebServerBase {
 public:
  void init() {}
  void add_handler(AsyncWebHandler *) {}
};
}  // namespace web_server_base
}  // namespace esphome
""",
}

HARNESS = r"""
// Multi-TU: inline constexpr catalog arrays share pointer identity across translation units.
#include "heatwhisper.h"
#include "picker.h"
#include "picker_ui.h"
#include <cassert>
#include <cstdio>
#include <cstring>

using namespace esphome;
using namespace esphome::heatwhisper;

static_assert(sizeof(HwMeta{}) == 28, "catalog rows must use compact pooled string indices");

struct TestHW : HeatWhisperComponent {
  using HeatWhisperComponent::activate_model_;
  using HeatWhisperComponent::on_frame_;
  using HeatWhisperComponent::writes_;
};

struct TestPicker {
  // HeatWhisperPickerHandler is final; drive it through public handleRequest.
  web_server_base::WebServerBase base;
  HeatWhisperPickerHandler handler;
  explicit TestPicker(HeatWhisperComponent *p) : handler(&base, p) {}
  std::string list_json() {
    AsyncWebServerRequest req;
    req.url_ = "/heatwhisper/registers";
    req.args_["format"] = "json";
    handler.handleRequest(&req);
    return req.last_body_;
  }
};

static std::string json_row(const std::string &j, const char *addr_key) {
  auto p = j.find(addr_key);
  if (p == std::string::npos) return "";
  return j.substr(p, j.find('}', p) - p);
}

static void reset_app() {
  App.sensors.clear(); App.numbers.clear(); App.switches.clear(); App.selects.clear(); App.buttons.clear();
  App.reboot_count = 0;
}
static size_t non_system_switches() {
  size_t n = 0;
  for (const auto &s : App.switches)
    if (s != "Unlock Register Picker") n++;
  return n;
}
static size_t entity_count() {
  return App.sensors.size() + App.numbers.size() + non_system_switches() + App.selects.size();
}
// 5C 00 20 6D LEN [3 pad bytes] model-bytes CHK; parse_model reads f[8..n-2].
static std::vector<uint8_t> announcement(const char *model) {
  std::vector<uint8_t> f = {0x5C, 0x00, 0x20, 0x6D, 0x00, 0x00, 0x00, 0x00};
  for (const char *p = model; *p; p++) f.push_back((uint8_t) *p);
  f[4] = (uint8_t) (f.size() - 5);
  f.push_back(nibe::calc_crc_5c(f.data()));
  return f;
}

int main() {
  // 1. Known name selects that model's array.
  {
    TestHW hw;
    assert(hw.activate_model_("F750"));
    assert(hw.model_known());
    assert(hw.active_model() != nullptr);
    assert(hw.active_model()->meta_idx == HW_MODEL_F750);
    assert(strcmp(hw.active_model()->name, "F750") == 0);
  }
  // 2. Unknown/empty names select fallback metadata and return false.
  {
    TestHW hw;
    assert(hw.activate_model_("F750"));
    assert(!hw.activate_model_("NoSuchModel"));
    assert(!hw.model_known());
    assert(hw.active_model() == nullptr);
    assert(hw.meta_for(40004) == &HW_FALLBACK_META[0]);
    assert(hw.meta_for(40018) == nullptr);  // not a fallback register
    assert(!hw.activate_model_(""));
    assert(hw.meta_for(40004) == &HW_FALLBACK_META[0]);
  }
  // 3. Model-scoped lookup never borrows an address absent from the active map.
  {
    TestHW hw;
    assert(hw.activate_model_("F750"));
    assert(hw.meta_for(40018) != nullptr);
    assert(hw.meta_for(40011) == nullptr);
    assert(hw.activate_model_("F1345"));
    const HwMeta *v = hw.meta_for(40011);
    assert(v != nullptr && v->rw == 0 && v->size == HW_S16);
    assert(strcmp(HW_STRINGS[v->title_idx], "EB100-EP15-BT3 Return temp") == 0);
  }
  // 4. No pinned model: setup immediately registers read-only fallback
  //    sensors, and loop never performs delayed entity registration.
  {
    reset_app();
    TestHW hw;
    stub_millis = 1000;
    hw.setup();
    assert(!hw.model_known());
    assert(entity_count() == 10);
    assert(App.sensors.size() == 10);
    assert(App.numbers.empty() && non_system_switches() == 0 && App.selects.empty());
    stub_millis = 121000;
    hw.loop();
    assert(entity_count() == 10);
    assert(App.sensors.size() == 10);
  }
  // 5. A known announcement activates/persists metadata but leaves the
  //    conservative entities in place until an adoption/control reboot.
  {
    reset_app();
    TestHW hw;
    stub_millis = 0;
    hw.setup();
    auto f = announcement("F750");
    hw.on_frame_(f.data(), (uint8_t) f.size());
    assert(hw.model_known());
    assert(hw.active_model()->meta_idx == HW_MODEL_F750);
    assert(entity_count() == 10);
    assert(App.sensors.size() == 10);
    assert(App.numbers.empty() && non_system_switches() == 0 && App.selects.empty());
    assert(!hw.model_reboot_required());
  }
  // 5b. Defaults are filtered against each active model's own map.
  {
    reset_app();
    TestHW hw;
    hw.set_model("F1345");
    hw.setup();
    assert(entity_count() == 16);
    assert(App.sensors.size() == 16);
    assert(std::find(App.sensors.begin(), App.sensors.end(), "Supply Temp S1") == App.sensors.end());

    reset_app();
    TestHW f370;
    f370.set_model("F370");
    f370.setup();
    assert(entity_count() == 16);
    assert(std::find(App.sensors.begin(), App.sensors.end(), "Degree Minutes") == App.sensors.end());

    reset_app();
    TestHW f470;
    f470.set_model("F470");
    f470.setup();
    assert(entity_count() == 16);
    assert(std::find(App.sensors.begin(), App.sensors.end(), "Degree Minutes") == App.sensors.end());
  }
  // 6. Different announcement after creation: reboot required, writes
  //    disabled, metadata under existing entities untouched.
  {
    reset_app();
    TestHW hw;
    hw.set_model("F750");
    hw.setup();
    assert(hw.model_known());
    assert(entity_count() == HW_DEFAULTS_N);
    const HwMeta *before = hw.meta_for(40018);
    size_t n_before = entity_count();
    assert(hw.writes_.empty());  // Task 3 authorization gate drops the factory startup reset
    auto f = announcement("F1345");
    hw.on_frame_(f.data(), (uint8_t) f.size());
    assert(hw.model_reboot_required());
    assert(hw.active_model()->meta_idx == HW_MODEL_F750);  // not swapped
    assert(hw.meta_for(40018) == before);
    assert(entity_count() == n_before);  // no rebuild
    assert(hw.writes_.empty());  // queued writes dropped
    hw.queue_write(47011, 5);
    assert(hw.writes_.empty());  // new writes dropped
    assert(!hw.register_write_allowed(47011));
    hw.set_api_provisioned_for_test(true);
    hw.set_picker_unlocked(true);
    TestPicker picker(&hw);
    AsyncWebServerRequest save_req;
    save_req.method_ = HTTP_POST;
    save_req.url_ = "/heatwhisper/registers/save";
    save_req.headers_["X-HeatWhisper-Request"] = "1";
    save_req.args_["addrs"] = "40004";
    picker.handler.handleRequest(&save_req);
    assert(save_req.last_code_ == 409);
    std::string j = picker.list_json();
    assert(j.find("\"model\":\"F750\"") != std::string::npos);
    assert(j.find("\"model\":\"F1345\"") == std::string::npos);
    assert(j.find("\"runtime\":{\"mode\":\"nibe\",\"model\":\"F750\"}") != std::string::npos);
    assert(j.find("\"reboot_required\":1") != std::string::npos);
    std::string row = json_row(j, "\"a\":40018");
    assert(row.find("Hot Gas Temp") != std::string::npos);
  }
  // 7. Matching announcement leaves state alone.
  {
    reset_app();
    TestHW hw;
    hw.set_model("F750");
    hw.setup();
    auto f = announcement("F750");
    hw.on_frame_(f.data(), (uint8_t) f.size());
    assert(!hw.model_reboot_required());
    assert(hw.model_known());
  }
  // 8. Unknown announcements keep fallback sensors and never require a rebuild.
  {
    reset_app();
    TestHW hw;
    hw.setup();
    auto f = announcement("TotallyUnknown");
    hw.on_frame_(f.data(), (uint8_t) f.size());
    assert(!hw.model_known());
    assert(App.sensors.size() == 10);
    assert(App.numbers.empty());
    auto again = announcement("AnotherUnknown");
    hw.on_frame_(again.data(), (uint8_t) again.size());
    assert(!hw.model_reboot_required());
    assert(hw.active_model() == nullptr);
    assert(App.sensors.size() == 10);
  }
  // 8b. Before the model-specific reboot, later known announcements update
  //     active metadata without rebuilding the fallback entities.
  {
    reset_app();
    TestHW hw;
    hw.setup();
    auto first = announcement("F750");
    hw.on_frame_(first.data(), (uint8_t) first.size());
    assert(hw.active_model()->meta_idx == HW_MODEL_F750);
    auto second = announcement("F1345");
    hw.on_frame_(second.data(), (uint8_t) second.size());
    assert(hw.model_known());
    assert(hw.active_model()->meta_idx == HW_MODEL_F1345);
    assert(!hw.model_reboot_required());
    assert(entity_count() == 10);
    assert(App.numbers.empty() && non_system_switches() == 0 && App.selects.empty());
  }
  // 9. Picker JSON follows the active model (member meta_for, not globals).
  {
    reset_app();
    TestHW hw;
    TestPicker picker(&hw);
    std::string j = picker.list_json();
    assert(j.find("\"model\":null") != std::string::npos);  // waiting notice
    assert(j.find("\"a\":40018") == std::string::npos);  // not a fallback register
    hw.set_model("F750");
    assert(hw.activate_model_("F750"));
    j = picker.list_json();
    assert(j.find("\"model\":\"F750\"") != std::string::npos);
    std::string row = json_row(j, "\"a\":40018");
    assert(row.find("\"kind\":\"sensor\"") != std::string::npos);
    assert(row.find("\"tier\":0") != std::string::npos);
    hw.set_model("F1345");
    assert(hw.activate_model_("F1345"));
    j = picker.list_json();
    assert(j.find("\"model\":\"F1345\"") != std::string::npos);
    assert(json_row(j, "\"a\":40008").empty());
    row = json_row(j, "\"a\":40011");
    assert(row.find("EB100-EP15-BT3 Return temp") != std::string::npos);
    assert(row.find("\"kind\":\"sensor\"") != std::string::npos);
    assert(row.find("\"tier\":0") != std::string::npos);
  }
  // 10. Auto-reboot once after first known 0x6D announcement in fallback mode; unknown does not.
  {
    reset_app();
    stub_millis = 1000;
    TestHW hw;
    hw.setup();
    auto send_ann = [&](const char *name) {
      std::vector<uint8_t> f = {0x5C, 0x00, 0x20, 0x6D, 0x00, 0x00, 0x00, 0x00};
      for (const char *p = name; *p; p++) f.push_back((uint8_t) *p);
      f[4] = (uint8_t) (f.size() - 5);
      f.push_back(nibe::calc_crc_5c(f.data()));
      hw.on_frame_(f.data(), (uint8_t) f.size());
    };
    send_ann("UNKNOWN_PUMP");
    stub_millis = 10000;
    hw.loop();
    assert(App.reboot_count == 0);
    assert(!hw.model_known());
    assert(hw.get_model() == "UNKNOWN_PUMP");

    stub_millis = 11000;
    send_ann("F750");
    assert(hw.get_model() == "F750");
    stub_millis = 11000 + kModelDetectRebootDelayMs - 1;
    hw.loop();
    assert(App.reboot_count == 0);
    stub_millis = 11000 + kModelDetectRebootDelayMs;
    hw.loop();
    assert(App.reboot_count == 1);
    hw.loop();
    assert(App.reboot_count == 1);
  }
  // 11. Chunked JSON streaming, compact catalog bounds, security headers, and Picker UI v2 HTML.
  {
    reset_app();
    TestHW hw;
    hw.set_model("F750");
    hw.setup();
    TestPicker picker(&hw);

    AsyncWebServerRequest json_req;
    json_req.method_ = HTTP_GET;
    json_req.url_ = "/heatwhisper/registers";
    json_req.args_["format"] = "json";
    picker.handler.handleRequest(&json_req);
    assert(json_req.last_code_ == 200);
    assert(json_req.last_content_type_ == "application/json");
    assert(json_req.last_chunk_count_ > 1);
    assert(json_req.last_max_chunk_ <= 1024);
    assert(json_req.last_headers_["Cache-Control"] == "no-store");
    assert(json_req.last_headers_["X-Content-Type-Options"] == "nosniff");
    assert(!json_req.last_body_.empty() && json_req.last_body_.front() == '{' && json_req.last_body_.back() == '}');

    std::string r40004 = json_row(json_req.last_body_, "\"a\":40004");
    assert(r40004.find("\"min\":-500,\"max\":500,\"f\":10") != std::string::npos);
    std::string r47011 = json_row(json_req.last_body_, "\"a\":47011");
    assert(r47011.find("\"min\":-10,\"max\":10") != std::string::npos);
    assert(r47011.find("\"f\":") == std::string::npos);
    std::string r48132 = json_row(json_req.last_body_, "\"a\":48132");
    assert(r48132.find("\"min\":") == std::string::npos);
    assert(r48132.find("\"max\":") == std::string::npos);
    assert(r48132.find("\"f\":") == std::string::npos);

    AsyncWebServerRequest html_req;
    html_req.method_ = HTTP_GET;
    html_req.url_ = "/heatwhisper/registers";
    picker.handler.handleRequest(&html_req);
    assert(html_req.last_code_ == 200);
    assert(html_req.last_content_type_ == "text/html; charset=utf-8");
    assert(html_req.last_headers_["Content-Encoding"] == "gzip");
    assert(html_req.last_headers_["Cache-Control"] == "no-store");
    assert(html_req.last_headers_["X-Content-Type-Options"] == "nosniff");
    assert(html_req.last_body_.size() == HW_PICKER_HTML_GZ_LEN);
    assert(html_req.last_body_.size() >= 2 &&
           (uint8_t) html_req.last_body_[0] == 0x1F &&
           (uint8_t) html_req.last_body_[1] == 0x8B);
  }
  printf("runtime catalog harness ok\n");
  return 0;
}
"""


def _read(p):
    with open(p) as fh:
        return fh.read()


def _compile_and_run():
    with tempfile.TemporaryDirectory() as td:
        for rel, content in STUBS.items():
            p = os.path.join(td, rel)
            os.makedirs(os.path.dirname(p), exist_ok=True)
            with open(p, "w") as fh:
                fh.write(content)
        src = os.path.join(td, "harness.cpp")
        exe = os.path.join(td, "harness")
        with open(src, "w") as fh:
            fh.write(HARNESS)
        p = subprocess.run(
            ["g++", "-std=c++17", "-Wall", "-Werror", "-DUSE_NETWORK",
             src, *COMPONENT_CPP_PATHS, "-o", exe, f"-I{td}", f"-I{COMP}"],
            capture_output=True, text=True)
        assert p.returncode == 0, f"compile failed:\n{p.stderr}"
        p = subprocess.run([exe], capture_output=True, text=True)
        assert p.returncode == 0, f"harness failed:\n{p.stdout}\n{p.stderr}"
        assert "runtime catalog harness ok" in p.stdout


def test_runtime_catalog_harness():
    _compile_and_run()


def test_no_global_metadata_tables():
    blob = _read(HDR) + "".join(_read(p) for p in COMPONENT_CPP_PATHS)
    for gone in ("HW_META[", "HW_META_N", "HW_TITLES", "HW_STRS", "HW_HINTS",
                 "HwTitle", "HwStr", "HwHint"):
        assert gone not in blob, f"removed global table still referenced: {gone}"


def test_create_entities_uses_member_meta_for():
    body = _read(CPP).split("void HeatWhisperComponent::create_entities")[1] \
                     .split("void HeatWhisperComponent::setup")[0]
    assert "meta_for(addr)" in body
    assert "hint_kind" in body and "opts_idx" in body


def test_list_json_uses_member_meta_for():
    body = _read(PICKER_CPP).split("HeatWhisperPickerHandler::list_json_")[1] \
                            .split("HeatWhisperPickerHandler::handle_save_")[0]
    assert "parent_->meta_for" in body
    assert "active_model()" in body


def test_setup_activates_pinned_model():
    body = _read(CPP).split("void HeatWhisperComponent::setup")[1] \
                     .split("static std::string hw_hex")[0]
    assert "activate_model_(model_)" in body


def test_no_delayed_entity_registration_path():
    blob = _read(HDR) + _read(CPP)
    assert "kModelDetectTimeoutMs" not in blob
    assert "detect_start_" not in blob
    assert "entities_created_" not in blob


def test_queue_write_gates_on_reboot_required():
    body = _read(HDR).split("QueueResult queue_write")[1].split("void add_sensor")[0]
    assert "model_reboot_required_" in body


def test_meta_for_is_const_member():
    assert "const HwMeta *meta_for(uint16_t addr) const" in _read(HDR)