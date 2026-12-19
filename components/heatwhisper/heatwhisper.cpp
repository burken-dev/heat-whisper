// components/heatwhisper/heatwhisper.cpp (core loop + router + LE decoder)
#include "heatwhisper.h"
#include "picker.h"
#include "esphome/components/sensor/filter.h"
#include "esphome/core/hal.h"
#include "esphome/core/helpers.h"
#ifdef USE_API_NOISE
#include "esphome/components/api/api_server.h"
#endif
#ifdef USE_LOGGER
#include "esphome/components/logger/logger.h"
#endif
#include <algorithm>
#include <cmath>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <limits>
#ifdef HW_USE_THREAD_DISPATCH
#define HW_STATE_LOCK() std::lock_guard<std::mutex> hw_state_lock_(this->state_mu_)
#else
#define HW_STATE_LOCK() ((void) 0)
#endif
namespace esphome {
namespace heatwhisper {
static const uint32_t HW_SEL_TYPE = 0x6E696273UL;     // v1 legacy (108B): read fallback for OTA migration
static const uint32_t HW_SEL_V2_TYPE = 0x6E696274UL;  // v2 (116B): includes per-slot ro_mask
void HeatWhisperComponent::sync_preferences_() const {
  if (global_preferences != nullptr) global_preferences->sync();
}
// Active-model selection: known names pin that model's sorted array; anything
// else (unknown/empty) falls back to read-only HW_FALLBACK_META.
bool HeatWhisperComponent::activate_model_(const std::string &model) {
  for (uint8_t i = 0; i < HW_MODELS_N; i++) {
    if (model == HW_MODELS[i].name) {
      HW_STATE_LOCK();
      active_model_ = &HW_MODELS[i];
      model_known_ = true;
      return true;
    }
  }
  HW_STATE_LOCK();
  active_model_ = nullptr;
  model_known_ = false;
  return false;
}
const HwMeta *HeatWhisperComponent::meta_for_model_(const HwModel *am, uint16_t addr) {
  if (am != nullptr) {
    const uint16_t *idxs = am->meta_idx;
    uint16_t n = am->meta_n;
    auto it = std::lower_bound(idxs, idxs + n, addr,
                               [](uint16_t idx, uint16_t a) { return HW_META_POOL[idx].addr < a; });
    return (it != idxs + n && HW_META_POOL[*it].addr == addr) ? &HW_META_POOL[*it] : nullptr;
  }
  auto it = std::lower_bound(HW_FALLBACK_META, HW_FALLBACK_META + HW_FALLBACK_META_N, addr,
                             [](const HwMeta &m, uint16_t a) { return m.addr < a; });
  return (it != HW_FALLBACK_META + HW_FALLBACK_META_N && it->addr == addr) ? it : nullptr;
}
const HwMeta *HeatWhisperComponent::meta_for(uint16_t addr) const {
  const HwModel *am = nullptr;
  {
    HW_STATE_LOCK();
    am = active_model_;
  }
  return meta_for_model_(am, addr);
}
bool HeatWhisperComponent::load_selection(HeatWhisperSelection *out) {
  if (out == nullptr) return false;
  auto normalize = [this](HeatWhisperSelection *selection) {
    bool force_ro = security_mode() != SecurityMode::CONTROL;
    uint16_t count = 0;
    uint64_t ro_mask = 0;
    for (uint16_t i = 0; i < selection->count; i++) {
      uint16_t addr = selection->addrs[i];
      if (meta_for(addr) == nullptr) {
        ESP_LOGW("heatwhisper", "Skipping unknown saved register %u (map updated after save?)", addr);
        continue;
      }
      selection->addrs[count] = addr;
      if (force_ro || selection->is_ro(i)) ro_mask |= (uint64_t{1} << count);
      count++;
    }
    selection->count = count;
    selection->reserved = 0;
    selection->set_ro_mask(ro_mask);
    for (uint16_t i = count; i < HW_MAX_SELECTION; i++) selection->addrs[i] = 0;
  };
  ESPPreferenceObject pref = global_preferences->make_preference<HeatWhisperSelection>(HW_SEL_V2_TYPE, true);
  if (pref.load(out) && out->version == 2 && out->count <= HW_MAX_SELECTION) {
    normalize(out);
    return true;
  }
  HeatWhisperSelectionV1 v1{};
  ESPPreferenceObject v1_pref = global_preferences->make_preference<HeatWhisperSelectionV1>(HW_SEL_TYPE, true);
  if (v1_pref.load(&v1) && v1.version == 1 && v1.count <= HW_MAX_SELECTION) {
    safety::migrate_v1_to_v2(v1, out, [this](uint16_t addr) {
      const HwMeta *m = this->meta_for(addr);
      if (m == nullptr) return false;
      return addr == 43005 || safety::is_unclamped(addr, m->rw, m->min, m->max, m->hint_kind);
    });
    normalize(out);
    return true;
  }
  return false;
}
bool HeatWhisperComponent::save_selection(const uint16_t *addrs, uint16_t n, uint64_t ro_mask) {
  if (n > HW_MAX_SELECTION) return false;
  HeatWhisperSelection s{};
  s.version = 2;
  s.count = n;
  s.set_ro_mask(ro_mask);
  if (n) memcpy(s.addrs, addrs, n * sizeof(uint16_t));
  ESPPreferenceObject pref = global_preferences->make_preference<HeatWhisperSelection>(HW_SEL_V2_TYPE, true);
  if (!pref.save(&s)) return false;
  sync_preferences_();
  {
    HW_STATE_LOCK();
    saved_sel_ = s;
    has_saved_sel_ = true;
  }
  return true;
}
void HeatWhisperComponent::refresh_saved_selection_() {
  HeatWhisperSelection sel{};
  bool has = load_selection(&sel);
  HW_STATE_LOCK();
  has_saved_sel_ = has;
  if (has) saved_sel_ = sel;
  else saved_sel_ = HeatWhisperSelection{};
}
static const uint32_t HW_GRANT_TYPE = 0x68776367UL;  // "hwcg": control grant only, never mode
static const uint32_t HW_MODE_TYPE = 0x68776D6FUL;  // keep: runtime mode survives OTA
static const uint32_t HW_OTA_ALARM_TYPE = 0x68776F41UL;  // "hwoA": OTA-caused alarm-251 reset, one-shot
struct HeatWhisperOtaAlarm {
  uint32_t version{1};
  uint8_t pending{0};
  uint8_t reserved[3]{};
};
static_assert(sizeof(HeatWhisperOtaAlarm{}) == 8, "OTA alarm flag layout");
static constexpr int32_t kModbusCommAlarm = 251;  // 45001 raw: MODBUS40 comm loss
bool HeatWhisperComponent::load_mode(HeatWhisperMode *out) {
  ESPPreferenceObject pref = global_preferences->make_preference<HeatWhisperMode>(HW_MODE_TYPE, true);
  if (!pref.load(out) || out->version != 1 || out->mode > 1) return false;
  out->model[sizeof(out->model) - 1] = '\0';
  return true;
}
bool HeatWhisperComponent::save_mode(uint8_t mode, const char *model) {
  if (mode > 1 || model == nullptr) return false;
  HeatWhisperMode m{};
  m.version = 1;
  m.mode = mode;
  strncpy(m.model, model, sizeof(m.model) - 1);
  ESPPreferenceObject pref = global_preferences->make_preference<HeatWhisperMode>(HW_MODE_TYPE, true);
  if (!pref.save(&m)) return false;
  sync_preferences_();
  return true;
}

bool HeatWhisperComponent::api_provisioned() const {
  if (api_provisioned_override_ >= 0) return api_provisioned_override_ != 0;
#ifdef USE_API_NOISE
  return esphome::api::global_api_server != nullptr &&
         esphome::api::global_api_server->get_noise_ctx().has_psk();
#else
  return false;
#endif
}

const char *HeatWhisperComponent::security_mode_text() const {
  switch (security_mode()) {
    case SecurityMode::UNCLAIMED: return "unclaimed";
    case SecurityMode::CLAIMED: return "claimed";
    case SecurityMode::CONTROL: return "control";
  }
  return "unclaimed";
}

void HeatWhisperComponent::set_picker_unlocked(bool unlocked) {
  if (unlocked && !api_provisioned()) {
    {
      HW_STATE_LOCK();
      picker_unlocked_ = false;
    }
    ESP_LOGW("heatwhisper", "Cannot unlock register picker before Home Assistant provisions an API encryption key");
    if (picker_unlock_switch_ != nullptr) picker_unlock_switch_->publish_state(false);
    return;
  }
  {
    HW_STATE_LOCK();
    picker_unlocked_ = unlocked;
    if (unlocked) picker_unlock_ms_ = millis();
  }
  if (picker_unlock_switch_ != nullptr) picker_unlock_switch_->publish_state(unlocked);
}

void HeatWhisperComponent::load_grant_() {
  {
    HW_STATE_LOCK();
    grant_present_ = false;
    grant_ = ControlGrant{};
  }
  ESPPreferenceObject pref = global_preferences->make_preference<ControlGrant>(HW_GRANT_TYPE, true);
  ControlGrant stored{};
  bool loaded = pref.load(&stored);
  if (!api_provisioned()) {
    if (loaded) invalidate_control_grant();  // unclaimed boot persistently clears any grant
    return;
  }
  if (!loaded) return;
  if (!grant_valid(&stored)) {
    invalidate_control_grant();  // corrupt state fails closed and is cleared
    return;
  }
  if (stored.pending_reboot != 0) {
    stored.pending_reboot = 0;  // the boot after explicit enablement consumes the flag
    pref.save(&stored);
    sync_preferences_();
  }
  const HwModel *am = nullptr;
  {
    HW_STATE_LOCK();
    grant_ = stored;
    grant_present_ = true;
    am = active_model_;
  }
  // Unknown autodetect models may still announce after boot; validate known
  // model/protocol bindings now, otherwise leave the grant for that announcement.
  if (am != nullptr) (void) security_mode();
}

void HeatWhisperComponent::invalidate_control_grant() const {
  {
    HW_STATE_LOCK();
    grant_present_ = false;
    grant_ = ControlGrant{};
  }
  ControlGrant cleared{};
  cleared.version = 0;  // invalid on the next load; ESPHome preferences have no erase API
  ESPPreferenceObject pref = global_preferences->make_preference<ControlGrant>(HW_GRANT_TYPE, true);
  pref.save(&cleared);
  sync_preferences_();
}

void HeatWhisperComponent::revoke_control_grant() {
  invalidate_control_grant();
  {
    HW_STATE_LOCK();
    while (!writes_.empty()) {
      write_status_.begin(writes_.front().addr, writes_.front().raw, writes_.front().dedupe);
      writes_.pop_failed();
      write_status_.failed();
    }
  }
  publish_write_diagnostics_();
}

SecurityMode HeatWhisperComponent::compute_security_mode_no_nvs_locked_(bool provisioned) const {
  if (!provisioned) return SecurityMode::UNCLAIMED;
  if (!grant_present_) return SecurityMode::CLAIMED;
  if (!grant_valid(&grant_)) return SecurityMode::CLAIMED;
  bool protocol_matches = grant_.protocol == (modbus_ ? 1u : 0u);
  if (!protocol_matches) return SecurityMode::CLAIMED;
  if (active_model_ == nullptr) return SecurityMode::CLAIMED;
  bool model_matches = strcmp(active_model_->name, grant_.confirmed_model) == 0;
  if (!model_matches) return SecurityMode::CLAIMED;
  return effective_mode(true, &grant_, model_matches, protocol_matches);
}

SecurityMode HeatWhisperComponent::security_mode() const {
  bool provisioned = api_provisioned();
  bool should_invalidate = false;
  SecurityMode result = SecurityMode::CLAIMED;
  {
    HW_STATE_LOCK();
    if (!provisioned) {
      should_invalidate = grant_present_;
      result = SecurityMode::UNCLAIMED;
    } else if (!grant_present_) {
      result = SecurityMode::CLAIMED;
    } else if (!grant_valid(&grant_)) {
      should_invalidate = true;
      result = SecurityMode::CLAIMED;
    } else {
      bool protocol_matches = grant_.protocol == (modbus_ ? 1u : 0u);
      if (!protocol_matches) {
        should_invalidate = true;
        result = SecurityMode::CLAIMED;
      } else if (active_model_ == nullptr) {
        // Autodetect may not have announced yet after OTA. Stay read-only without
        // destroying a grant that the forthcoming announcement can still confirm.
        result = SecurityMode::CLAIMED;
      } else {
        bool model_matches = strcmp(active_model_->name, grant_.confirmed_model) == 0;
        if (!model_matches) {
          should_invalidate = true;
          result = SecurityMode::CLAIMED;
        } else {
          result = effective_mode(true, &grant_, model_matches, protocol_matches);
        }
      }
    }
  }
  if (should_invalidate) invalidate_control_grant();
  return result;
}

bool HeatWhisperComponent::enable_control(const std::string &model, uint8_t protocol,
                                          const std::string &firmware_confirmation) {
  if (!api_provisioned()) return false;
  if (firmware_confirmation != HW_FW_VERSION) return false;
  bool reboot_req = false, known = false, modbus_flag = false;
  const HwModel *am = nullptr;
  {
    HW_STATE_LOCK();
    reboot_req = model_reboot_required_;
    known = model_known_;
    am = active_model_;
    modbus_flag = modbus_;
  }
  if (reboot_req) return false;
  if (!known || am == nullptr || model != am->name) return false;
  if (model.size() >= sizeof(grant_.confirmed_model)) return false;
  if (protocol != (modbus_flag ? 1u : 0u)) return false;

  ControlGrant next{};
  next.version = kControlGrantVersion;
  next.protocol = protocol;
  strncpy(next.confirmed_model, model.c_str(), sizeof(next.confirmed_model) - 1);
  next.pending_reboot = 1;  // writes stay blocked until the next boot clears this flag
  ESPPreferenceObject pref = global_preferences->make_preference<ControlGrant>(HW_GRANT_TYPE, true);
  if (!pref.save(&next)) return false;
  sync_preferences_();
  {
    HW_STATE_LOCK();
    grant_ = next;
    grant_present_ = true;
    while (!writes_.empty()) {
      write_status_.begin(writes_.front().addr, writes_.front().raw, writes_.front().dedupe);
      writes_.pop_failed();
      write_status_.failed();
    }
  }
  publish_write_diagnostics_();
  return true;
}

bool HeatWhisperComponent::disable_control() {
  revoke_control_grant();
  return true;
}

void HeatWhisperComponent::record_bus_success_() {
  HW_STATE_LOCK();
  bus_health_.record_success(millis());
  bus_fresh_ = true;
}

bool HeatWhisperComponent::bus_healthy() const {
  HW_STATE_LOCK();
  uint32_t timeout = modbus_ ? kModbusStaleMs : kNibeStaleMs;
  return bus_health_.healthy(millis(), timeout);
}

uint32_t HeatWhisperComponent::bus_age_ms() const {
  HW_STATE_LOCK();
  return bus_health_.age_ms(millis());
}

const char *HeatWhisperComponent::write_status_to_text_(WriteStatus st) {
  switch (st) {
    case WriteStatus::NONE: return "none";
    case WriteStatus::PENDING: return "pending";
    case WriteStatus::SENT: return "sent";
    case WriteStatus::ACCEPTED: return "accepted";
    case WriteStatus::CONFIRMED: return "confirmed";
    case WriteStatus::FAILED: return "failed";
  }
  return "none";
}

const char *HeatWhisperComponent::write_status_text() const {
  WriteStatus st = WriteStatus::NONE;
  {
    HW_STATE_LOCK();
    st = write_status_.status();
  }
  return write_status_to_text_(st);
}

uint16_t HeatWhisperComponent::last_write_addr() const {
  HW_STATE_LOCK();
  return write_status_.addr();
}

void HeatWhisperComponent::publish_write_diagnostics_(bool force) {
  WriteStatus st = WriteStatus::NONE;
  uint16_t addr = 0;
  {
    HW_STATE_LOCK();
    st = write_status_.status();
    addr = write_status_.addr();
  }
  if (!force && write_diagnostics_published_ && st == published_write_status_ && addr == published_write_addr_) {
    return;
  }
  bool first = !write_diagnostics_published_;
  if (last_write_register_sensor_ != nullptr && (force || first || addr != published_write_addr_)) {
    last_write_register_sensor_->publish_state((float) addr);
  }
  if (last_write_status_sensor_ != nullptr && (force || first || st != published_write_status_)) {
    last_write_status_sensor_->publish_state(write_status_to_text_(st));
  }
  published_write_status_ = st;
  published_write_addr_ = addr;
  write_diagnostics_published_ = true;
}

bool HeatWhisperComponent::register_write_allowed(uint16_t addr) const {
  bool reboot_req = false, stable = false, exp_models = false, known = false;
  {
    HW_STATE_LOCK();
    reboot_req = model_reboot_required_;
    stable = active_model_ != nullptr && active_model_->stable != 0;
    exp_models = experimental_models_;
    known = model_known_;
  }
  if (reboot_req) return false;
  if (!stable && !exp_models) return false;
  if (!nibe::is_writable(addr)) return false;
  const HwMeta *meta = meta_for(addr);
  if (meta == nullptr) return false;
  return can_write(security_mode(), known, bus_healthy(), meta->rw);
}

bool HeatWhisperComponent::request_alarm_reset() {
  if (security_mode() != SecurityMode::CONTROL || is_modbus() || !register_write_allowed(45171)) {
    return false;
  }
  queue_write(45171, 1, false);
  return true;
}
void HeatWhisperComponent::arm_ota_alarm_reset() {
  if (is_modbus()) return;  // alarm reset is native-NIBE only; leave no stale flag
  HeatWhisperOtaAlarm flag{};
  flag.version = 1;
  flag.pending = 1;
  ESPPreferenceObject pref = global_preferences->make_preference<HeatWhisperOtaAlarm>(HW_OTA_ALARM_TYPE, true);
  pref.save(&flag);
  sync_preferences_();
}
void HeatWhisperComponent::schedule_ota_reboot() {
  if (is_loop_thread_()) {
    arm_ota_alarm_reset();
  }
  ota_reboot_pending_.store(true);
#ifdef HW_USE_THREAD_DISPATCH
  App.wake_loop_threadsafe();
#endif
}
void HeatWhisperComponent::load_ota_alarm_flag_() {
  ota_alarm_reset_pending_ = false;
  HeatWhisperOtaAlarm flag{};
  ESPPreferenceObject pref = global_preferences->make_preference<HeatWhisperOtaAlarm>(HW_OTA_ALARM_TYPE, true);
  if (!pref.load(&flag) || flag.version != 1) return;
  ota_alarm_reset_pending_ = flag.pending != 0;
  if (modbus_ && ota_alarm_reset_pending_) consume_ota_alarm_flag_();
}
bool HeatWhisperComponent::consume_ota_alarm_flag_() {
  bool was = ota_alarm_reset_pending_;
  ota_alarm_reset_pending_ = false;
  HeatWhisperOtaAlarm flag{};
  flag.version = 1;
  ESPPreferenceObject pref = global_preferences->make_preference<HeatWhisperOtaAlarm>(HW_OTA_ALARM_TYPE, true);
  pref.save(&flag);
  sync_preferences_();
  return was;
}
// One-shot: after an OTA the pump may latch 251 while we were offline.
// Clear only when the live alarm reads exactly 251; any other value
// consumes the flag and leaves the alarm for the user.
void HeatWhisperComponent::maybe_reset_ota_alarm_() {
  if (!ota_alarm_reset_pending_ || last_alarm_raw_ < 0) return;
  int32_t alarm = last_alarm_raw_;
  consume_ota_alarm_flag_();
  if (alarm != kModbusCommAlarm) return;
  if (request_alarm_reset()) {
    ESP_LOGW("heatwhisper", "Clearing expected Modbus comm alarm (251) after firmware update");
  }
}

// apply_runtime_mode_: flash override wins over codegen; runs before entities
// so list_json_/create_entities see the effective mode. Nibe (0) clears any
// stale codegen model so "not heard yet" reads correctly.
void HeatWhisperComponent::apply_runtime_mode_() {
  HeatWhisperMode m{};
  if (!load_mode(&m)) return;
  if (m.mode == 0) {
    HW_STATE_LOCK();
    modbus_ = false;
    if (m.model[0] != '\0') {
      for (uint8_t i = 0; i < HW_MODELS_N; i++) {
        if (strcmp(m.model, HW_MODELS[i].name) == 0) {
          model_ = m.model;
          break;
        }
      }
    }
    return;
  }
  if (m.model[0] == '\0') return;
  for (uint8_t i = 0; i < HW_MODELS_N; i++) {
    if (strcmp(m.model, HW_MODELS[i].name) != 0) continue;
    for (uint8_t t = 0; t < HW_TRANSPORTS_N; t++) {
      if (HW_TRANSPORTS[t].model_idx == i) {
        HW_STATE_LOCK();
        modbus_ = true;
        model_ = m.model;
        modbus_addr_ = HW_TRANSPORTS[t].addr;
        return;
      }
    }
    return;  // known model but not modbus-capable: ignore override
  }
}
// Post-Task-5 name authority: factory names for the 17 HW_DEFAULTS addrs,
// sorted ascending by addr for std::lower_bound in base_name_for().
static const struct { uint16_t addr; const char *name; } HW_FACTORY_NAMES[] = {
  {40004, "BT1 Outdoor"}, {40008, "Supply Temp S1"}, {40012, "Return Temp"},
  {40013, "Hot Water Top BT7"}, {40014, "Hot Water BT6"}, {40033, "Room Temp S1"},
  {43005, "Degree Minutes"}, {43009, "Calculated Supply"}, {43084, "Electrical Addition Power"},
  {43086, "Operating Priority"}, {45001, "Alarm"}, {47011, "Heat Offset S1"},
  {47041, "Hot Water Comfort Mode"}, {47370, "Allow Additive Heating"}, {47371, "Allow Heating"},
  {47387, "Hot Water Production"}, {48132, "Temporary Lux"},
};
static const char *base_name_for(uint16_t addr) {
  const auto n = sizeof(HW_FACTORY_NAMES) / sizeof(HW_FACTORY_NAMES[0]);
  auto it = std::lower_bound(HW_FACTORY_NAMES, HW_FACTORY_NAMES + n, addr,
                             [](const decltype(HW_FACTORY_NAMES[0]) &m, uint16_t a) { return m.addr < a; });
  return (it != HW_FACTORY_NAMES + n && it->addr == addr) ? it->name : nullptr;
}
// Codegen-baked entity string indices (dc | uom<<8 packs into App.register_*
// entity_fields) now live per-row in HwMeta; all zeros = unitless.
// Parse hint opts "raw:label;raw:label" (labels carry \" and \\ escapes from _esc).
static void parse_opts(const char *opts, std::vector<int32_t> *raws, std::vector<std::string> *labels) {
  for (const char *p = opts; *p;) {
    const char *colon = strchr(p, ':');
    if (colon == nullptr) break;
    raws->push_back(atoi(std::string(p, colon).c_str()));
    std::string label;
    p = colon + 1;
    while (*p && *p != ';') {
      if (*p == '\\' && (p[1] == '"' || p[1] == '\\')) p++;
      label += *p++;
    }
    labels->push_back(label);
    if (*p == ';') p++;
  }
}
void HeatWhisperComponent::create_entities() {
  uint16_t n = 0;
  HeatWhisperSelection sel{};
  if (model_known_ && load_selection(&sel)) {
    n = sel.count;
  } else {
    n = std::min(HW_DEFAULTS_N, HW_MAX_SELECTION);
    sel.set_ro_mask(~uint64_t{0});  // defaults are sensors until a saved selection opts in
    memcpy(sel.addrs, HW_DEFAULTS, n * sizeof(uint16_t));
  }
  std::vector<uint32_t> used_hashes;  // catalog titles collide across models; skip dupes
  for (uint16_t i = 0; i < n; i++) {
    uint16_t addr = sel.addrs[i];
    const HwMeta *meta = meta_for(addr);
    if (meta == nullptr) { ESP_LOGW("heatwhisper", "Skipping unknown register %u (map updated after save?)", addr); continue; }
    const char *title = base_name_for(addr);  // post-Task-5 name authority; catalog title otherwise
    if (title == nullptr) title = HW_STRINGS[meta->title_idx];
    if (title == nullptr) { ESP_LOGW("heatwhisper", "Skipping register %u without catalog title", addr); continue; }
    // ponytail: canonical hash codegen passes to App.register_* (helpers.h),
    // not a hand mirror of object_id_for.
    uint32_t hash = fnv1_hash_object_id(title, strlen(title));
    bool dupe = false;
    for (uint32_t h : used_hashes)
      if (h == hash) { dupe = true; break; }
    if (dupe) { ESP_LOGW("heatwhisper", "Skipping register %u with duplicate object id", addr); continue; }
    int8_t hkind = meta->hint_kind;
    uint8_t kind = safety::resolve_kind(addr, meta->rw, hkind, sel.is_ro(i));
    if (addr < 20000 && kind != 0) kind = 0;  // 1xxxx range: queue_write drops writes, offer read-only
    if (kind == 0) {
      auto *sen = new HeatWhisperSensor();
      sen->set_register(addr);
      sen->set_accuracy_decimals(meta->factor >= 100 ? 2 : meta->factor >= 10 ? 1 : 0);
      uint32_t fields = (uint32_t) meta->dc | ((uint32_t) meta->uom << 8);
      if (meta->sc) sen->set_state_class((esphome::sensor::StateClass) meta->sc);
      // Throttle before Delta so throttled samples never advance DeltaFilter's
      // baseline, and keep discrete status/alarm registers unthrottled.
      const float inf = std::numeric_limits<float>::infinity();
      if (meta->factor > 1) {
        sen->set_filters({
          new esphome::sensor::ThrottleWithPriorityNanFilter(60000),
          new esphome::sensor::DeltaFilter(0.4f / (float) meta->factor, 0.0f, inf, 0.0f),
        });
      } else {
        sen->set_filters({
          new esphome::sensor::DeltaFilter(0.5f, 0.0f, inf, 0.0f),
        });
      }
      App.register_sensor(sen, title, hash, fields);
      add_sensor(sen);
    } else if (kind == 1) {
      float f = meta->factor ? (float) meta->factor : 1.0f;
      int32_t lo = 0, hi = 0;
      safety::number_raw_bounds(meta->size, meta->min, meta->max, &lo, &hi);
      if (meta->min == 0 && meta->max == 0) {
        ESP_LOGW("heatwhisper", "Register %u writable without catalog min/max; using type bounds [%d..%d]",
                 addr, (int) lo, (int) hi);
      }
      auto *num = new HeatWhisperNumber();
      num->set_parent(this);
      num->set_register(addr);
      num->traits.set_min_value((float) lo / f);
      num->traits.set_max_value((float) hi / f);
      num->traits.set_step(1.0f / f);  // one raw LSB; no step info in catalog
      uint32_t nfields = (uint32_t) meta->dc | ((uint32_t) meta->uom << 8);
      App.register_number(num, title, hash, nfields);
      add_number(num);
    } else if (kind == 2) {
      auto *sw = new HeatWhisperSwitch();
      sw->set_parent(this);
      sw->set_register(addr);
      App.register_switch(sw, title, hash, 0);
      add_switch(sw);
    } else if (kind == 3) {
      std::vector<int32_t> raws;
      std::vector<std::string> labels;
      parse_opts(HW_STRINGS[meta->opts_idx], &raws, &labels);
      if (labels.empty()) { ESP_LOGW("heatwhisper", "Skipping select %u with no options", addr); continue; }
      auto *sel = new HeatWhisperSelect();
      sel->set_parent(this);
      sel->set_register(addr);
      sel->set_mapping(raws);
      sel->set_labels(labels);
      App.register_select(sel, title, hash, 0);
      add_select(sel);
    } else {
      ESP_LOGW("heatwhisper", "Skipping register %u with unknown kind %u", addr, kind);
      continue;
    }
    used_hashes.push_back(hash);
  }
  if (picker_unlock_switch_ == nullptr) {
    picker_unlock_switch_ = new HeatWhisperPickerUnlockSwitch();
    picker_unlock_switch_->set_parent(this);
    const char *unlock_title = "Unlock Register Picker";
    App.register_switch(picker_unlock_switch_, unlock_title,
                        fnv1_hash_object_id(unlock_title, strlen(unlock_title)),
                        (uint32_t) ENTITY_CATEGORY_CONFIG << ENTITY_FIELD_ENTITY_CATEGORY_SHIFT);
    picker_unlock_switch_->publish_state(picker_unlocked_);
  }
  if (ota_upload_supported() && ota_unlock_switch_ == nullptr) {
    ota_unlock_switch_ = new HeatWhisperOtaUnlockSwitch();
    ota_unlock_switch_->set_parent(this);
    const char *ota_unlock_title = "Unlock Firmware Upload";
    App.register_switch(ota_unlock_switch_, ota_unlock_title,
                        fnv1_hash_object_id(ota_unlock_title, strlen(ota_unlock_title)),
                        (uint32_t) ENTITY_CATEGORY_CONFIG << ENTITY_FIELD_ENTITY_CATEGORY_SHIFT);
    ota_unlock_switch_->publish_state(ota_upload_unlocked_.load());
  }
  if (control_enabled() && !is_modbus()) {
    auto *reset = new HeatWhisperAlarmResetButton();
    reset->set_parent(this);
    const char *title = "Reset Heat Pump Alarm";
    App.register_button(reset, title, fnv1_hash_object_id(title, strlen(title)),
                        (uint32_t) ENTITY_CATEGORY_CONFIG << ENTITY_FIELD_ENTITY_CATEGORY_SHIFT);
  }
}
void HeatWhisperComponent::capture_loop_thread_() {
#ifdef USE_ESP32
  loop_task_ = xTaskGetCurrentTaskHandle();
#elif defined(HW_TEST_THREADS)
  loop_thread_id_ = std::this_thread::get_id();
#endif
}
bool HeatWhisperComponent::is_loop_thread_() const {
#ifdef USE_ESP32
  return loop_task_ == nullptr || xTaskGetCurrentTaskHandle() == loop_task_;
#elif defined(HW_TEST_THREADS)
  return loop_thread_id_ == std::thread::id{} || std::this_thread::get_id() == loop_thread_id_;
#else
  return true;
#endif
}
void HeatWhisperComponent::snapshot_for_picker(PickerSnapshot *out) const {
  if (out == nullptr) return;
  bool provisioned = api_provisioned();
  bool ota_sup = ota_upload_supported();
  bool ota_unlk = ota_upload_unlocked_.load();
  uint32_t now_ms = millis();
  HW_STATE_LOCK();
  out->active_model = active_model_;
  out->model_known = model_known_;
  out->model_reboot_required = model_reboot_required_;
  out->modbus = modbus_;
  out->modbus40_seen = modbus40_seen_;
  out->experimental_models = experimental_models_;
  out->model_empty = model_.empty();
  out->security_mode = compute_security_mode_no_nvs_locked_(provisioned);
  out->picker_unlocked = picker_unlocked_ && provisioned;
  out->control_pending_reboot = grant_present_ && grant_.pending_reboot != 0;
  uint32_t timeout = modbus_ ? kModbusStaleMs : kNibeStaleMs;
  out->bus_healthy = bus_health_.healthy(now_ms, timeout);
  out->write_status = write_status_.status();
  out->ota_upload_supported = ota_sup;
  out->ota_upload_unlocked = ota_sup && ota_unlk && provisioned;
  out->has_saved_sel = has_saved_sel_;
  if (has_saved_sel_) out->saved_sel = saved_sel_;
}
void HeatWhisperComponent::execute_picker_command_(PickerCommand *cmd) {
  if (cmd == nullptr) return;
  if (cmd->type == PickerCommand::SAVE_SELECTION) {
    if (!api_provisioned()) {
      cmd->http_status = 403;
      cmd->http_body = "unclaimed device: add HeatWhisper in Home Assistant first";
      return;
    }
    if (!picker_unlocked()) {
      cmd->http_status = 403;
      cmd->http_body = "picker locked: turn ON Unlock Register Picker in Home Assistant";
      return;
    }
    if (model_reboot_required()) {
      cmd->http_status = 409;
      cmd->http_body = "model changed: reboot required before saving selection";
      return;
    }
    if (!model_known()) {
      cmd->http_status = 409;
      cmd->http_body = "unknown model: selection locked; set protocol and model in YAML and flash";
      return;
    }
    bool force_ro = (security_mode() != SecurityMode::CONTROL);
    for (uint16_t k = 0; k < cmd->count; k++) {
      const HwMeta *meta = meta_for(cmd->addrs[k]);
      if (meta == nullptr || safety::effective_tier(cmd->addrs[k], meta->rw) == HW_TIER_RO) {
        cmd->ro_mask &= ~(uint64_t{1} << k);
      } else if (force_ro) {
        cmd->ro_mask |= (uint64_t{1} << k);
      }
    }
    if (!save_selection(cmd->addrs, cmd->count, cmd->ro_mask)) {
      cmd->http_status = 500;
      cmd->http_body = "save failed";
      return;
    }
    cmd->http_status = 200;
    cmd->http_body = "saved,reboot";
    return;
  }
  if (cmd->type == PickerCommand::SAVE_MODE) {
    if (!api_provisioned()) {
      cmd->http_status = 403;
      cmd->http_body = "unclaimed device: add HeatWhisper in Home Assistant first";
      return;
    }
    if (!picker_unlocked()) {
      cmd->http_status = 403;
      cmd->http_body = "picker locked: turn ON Unlock Register Picker in Home Assistant";
      return;
    }
    if (!model_known()) {
      cmd->http_status = 409;
      cmd->http_body = "unknown model: mode change locked; set protocol and model in YAML and flash";
      return;
    }
    if (cmd->mode == "nibe") {
      if (!cmd->model.empty()) {
        for (uint8_t i = 0; i < HW_MODELS_N; i++) {
          if (cmd->model == HW_MODELS[i].name && !HW_MODELS[i].stable && !experimental_models()) {
            cmd->http_status = 403;
            cmd->http_body = "experimental model requires experimental_models: true";
            return;
          }
        }
      }
      const char *m = cmd->model.empty() ? "" : cmd->model.c_str();
      if (!save_mode(0, m)) {
        cmd->http_status = 500;
        cmd->http_body = "save failed";
        return;
      }
      revoke_control_grant();
      set_model(cmd->model);
      cmd->http_status = 200;
      cmd->http_body = "saved,reboot";
      return;
    }
    if (!experimental_models()) {
      cmd->http_status = 403;
      cmd->http_body = "modbus_rtu is experimental; set experimental_models: true in YAML";
      return;
    }
    if (cmd->mode != "modbus" || cmd->model.empty() || cmd->model.size() >= 24) {
      cmd->http_status = 400;
      cmd->http_body = "need mode=nibe|modbus and a modbus model";
      return;
    }
    bool ok = false;  // must be a transports entry, not just any catalog model
    for (uint8_t i = 0; i < HW_MODELS_N && !ok; i++) {
      if (cmd->model != HW_MODELS[i].name) continue;
      if (!HW_MODELS[i].stable && !experimental_models()) continue;
      for (uint8_t t = 0; t < HW_TRANSPORTS_N; t++)
        if (HW_TRANSPORTS[t].model_idx == i) { ok = true; break; }
    }
    if (!ok) {
      cmd->http_status = 400;
      cmd->http_body = "unknown modbus model";
      return;
    }
    if (!save_mode(1, cmd->model.c_str())) {
      cmd->http_status = 500;
      cmd->http_body = "save failed";
      return;
    }
    revoke_control_grant();
    cmd->http_status = 200;
    cmd->http_body = "saved,reboot";
    return;
  }
  if (cmd->type == PickerCommand::ENABLE_CONTROL) {
    if (!api_provisioned()) {
      cmd->http_status = 403;
      cmd->http_body = "unclaimed device: add HeatWhisper in Home Assistant first";
      return;
    }
    if (!picker_unlocked()) {
      cmd->http_status = 403;
      cmd->http_body = "picker locked: turn ON Unlock Register Picker in Home Assistant";
      return;
    }
    if (!model_known()) {
      cmd->http_status = 409;
      cmd->http_body = "unknown model: control enable locked";
      return;
    }
    uint8_t active_protocol = is_modbus() ? 1 : 0;
    if (cmd->model.empty() || cmd->firmware.empty() || cmd->protocol > 1 ||
        cmd->protocol != active_protocol ||
        !enable_control(cmd->model, cmd->protocol, cmd->firmware)) {
      cmd->http_status = 400;
      cmd->http_body = "model, protocol=0|1 matching active transport, and exact firmware confirmation required";
      return;
    }
    cmd->http_status = 200;
    cmd->http_body = "saved,reboot";
    return;
  }
  if (cmd->type == PickerCommand::DISABLE_CONTROL) {
    if (!api_provisioned()) {
      cmd->http_status = 403;
      cmd->http_body = "unclaimed device: add HeatWhisper in Home Assistant first";
      return;
    }
    if (!picker_unlocked()) {
      cmd->http_status = 403;
      cmd->http_body = "picker locked: turn ON Unlock Register Picker in Home Assistant";
      return;
    }
    disable_control();
    cmd->http_status = 200;
    cmd->http_body = "disabled,reboot";
    return;
  }
  if (cmd->type == PickerCommand::RESET_ALARM) {
    if (!picker_unlocked()) {
      cmd->http_status = 403;
      cmd->http_body = "picker locked: turn ON Unlock Register Picker in Home Assistant";
      return;
    }
    if (!request_alarm_reset()) {
      cmd->http_status = 403;
      cmd->http_body = "alarm reset requires active NIBE control and a healthy pump connection";
      return;
    }
    cmd->http_status = 200;
    cmd->http_body = "alarm reset queued";
    return;
  }
}
bool HeatWhisperComponent::dispatch_picker_command(std::shared_ptr<PickerCommand> cmd) {
  if (!cmd) return false;
  if (is_loop_thread_()) {
    execute_picker_command_(cmd.get());
    cmd->done = true;
    return true;
  }
#ifdef HW_USE_THREAD_DISPATCH
  std::unique_lock<std::mutex> lk(cmd_mu_);
  if (!cmd_busy_cv_.wait_for(lk, std::chrono::milliseconds(2000),
                             [this]() { return !pending_cmd_ && !cmd_in_progress_; })) {
    return false;
  }
  pending_cmd_ = cmd;
  lk.unlock();
  App.wake_loop_threadsafe();
  lk.lock();
  if (!cmd_done_cv_.wait_for(lk, std::chrono::milliseconds(2000),
                             [&cmd]() { return cmd->done; })) {
    if (pending_cmd_ == cmd) {
      pending_cmd_.reset();
      cmd_busy_cv_.notify_one();
    }
    return false;
  }
  return true;
#else
  execute_picker_command_(cmd.get());
  cmd->done = true;
  return true;
#endif
}
void HeatWhisperComponent::process_pending_picker_command_() {
#ifdef HW_USE_THREAD_DISPATCH
  std::shared_ptr<PickerCommand> cmd;
  {
    std::lock_guard<std::mutex> lk(cmd_mu_);
    if (!pending_cmd_) return;
    cmd = std::move(pending_cmd_);
    cmd_in_progress_ = true;
  }
  execute_picker_command_(cmd.get());
  {
    std::lock_guard<std::mutex> lk(cmd_mu_);
    cmd->done = true;
    cmd_in_progress_ = false;
  }
  cmd_done_cv_.notify_all();
  cmd_busy_cv_.notify_one();
#endif
}
#ifdef USE_OTA_STATE_LISTENER
void HeatWhisperComponent::on_ota_global_state(esphome::ota::OTAState state, float /*progress*/,
                                               uint8_t /*error*/,
                                               esphome::ota::OTAComponent * /*component*/) {
  if (state == esphome::ota::OTA_COMPLETED) {
    arm_ota_alarm_reset();
  }
}
#endif
void HeatWhisperComponent::setup() {
  capture_loop_thread_();
  if (flow_pin_ != nullptr) {
    flow_pin_->setup();
    flow_pin_->digital_write(false);
  }
  apply_runtime_mode_();
  if (!model_.empty()) activate_model_(model_);  // codegen pin or NVS override
  load_grant_();
  load_ota_alarm_flag_();
  fallback_entities_ = !model_known_;
  create_entities();  // unpinned setup immediately exposes conservative fallback sensors
  refresh_saved_selection_();
  if (!modbus_) ensure_polled(45001);  // always poll alarm register for OTA alarm-251 recovery
#ifdef USE_OTA_STATE_LISTENER
  esphome::ota::get_global_ota_callback()->add_global_state_listener(this);
#endif
  publish_write_diagnostics_(true);
}
static std::string hw_hex(const uint8_t *d, size_t n) {
  char buf[8];
  std::string s;
  for (size_t i = 0; i < n && i < 24; i++) {
    snprintf(buf, sizeof(buf), "%02X ", d[i]);
    s += buf;
  }
  if (n > 24) s += "...";
  return s;
}
static bool wire_debug_enabled_() {
#if defined(USE_LOGGER) && defined(ESPHOME_LOG_HAS_DEBUG)
  return esphome::logger::global_logger != nullptr &&
         esphome::logger::global_logger->get_log_level("wire") >= ESPHOME_LOG_LEVEL_DEBUG;
#elif defined(USE_LOGGER)
  return false;
#elif defined(ESPHOME_LOG_HAS_DEBUG)
  return true;
#else
  return false;
#endif
}
void HeatWhisperComponent::tx_(const uint8_t *d, size_t len) {
  if (flow_pin_ != nullptr) flow_pin_->digital_write(true);
  write_array(d, len);
  flush();
  if (flow_pin_ != nullptr) {
    delayMicroseconds(1200);  // wait ~1.2ms at 9600 baud for shift register stop bit
    flow_pin_->digital_write(false);
  }
  if (wire_debug_enabled_()) {
    ESP_LOGD("wire", "TX: %s", hw_hex(d, len).c_str());
  }
}
void HeatWhisperComponent::loop() {
  capture_loop_thread_();
  process_pending_picker_command_();
  uint32_t loop_now = millis();
  {
    HW_STATE_LOCK();
    write_status_.tick(loop_now);
  }
  publish_write_diagnostics_();
  bool auto_lock_picker = false;
  {
    HW_STATE_LOCK();
    auto_lock_picker = picker_unlocked_ && (!api_provisioned() || (loop_now - picker_unlock_ms_) >= kPickerUnlockTimeoutMs);
  }
  if (auto_lock_picker) {
    set_picker_unlocked(false);
    ESP_LOGW("heatwhisper", "Register picker auto-locked");
  }
  if (ota_relock_pending_.exchange(false)) {
    if (ota_upload_unlocked_.load()) {
      set_ota_upload_unlocked(false);
      ESP_LOGW("heatwhisper", "Firmware upload switch auto-locked after upload");
    }
  }
  if (ota_upload_unlocked_.load() &&
      (!api_provisioned() || (loop_now - ota_unlock_ms_) >= kOtaUploadUnlockTimeoutMs)) {
    set_ota_upload_unlocked(false);
    ESP_LOGW("heatwhisper", "Firmware upload auto-locked");
  }
  if (ota_reboot_pending_.exchange(false) && !ota_reboot_armed_) {
    arm_ota_alarm_reset();
    ota_reboot_armed_ = true;
    ota_reboot_arm_ms_ = loop_now;
    ESP_LOGW("heatwhisper", "Firmware uploaded; rebooting in %ums", (unsigned) kOtaRebootDelayMs);
  }
  if (ota_reboot_armed_ && (loop_now - ota_reboot_arm_ms_) >= kOtaRebootDelayMs) {
    ota_reboot_armed_ = false;
    App.safe_reboot();
    return;
  }
  if (pending_model_reboot_ && (loop_now - model_detected_ms_) >= kModelDetectRebootDelayMs) {
    pending_model_reboot_ = false;
    ESP_LOGW("heatwhisper", "Rebooting to expose full entities for detected model %s", model_.c_str());
    App.safe_reboot();
    return;
  }
  if (bus_fresh_ && !bus_healthy()) {
    for (auto *sensor : sensors_) {
      // Feed NAN through DeltaFilter so recovery with the same value is not dropped,
      // and force-send if ThrottleFilter suppressed the unavailable transition.
      sensor->publish_state(NAN);
      if (!std::isnan(sensor->state)) sensor->internal_send_state_to_frontend(NAN);
    }
    ESP_LOGW("heatwhisper", "Bus data stale; register sensors marked unavailable");
    bus_fresh_ = false;
  }
  if (!modbus_) {
  uint8_t b;
  while (available()) { read_byte(&b); rx_.push_back(b); }
  if (rx_.size() > 512) rx_.erase(rx_.begin(), rx_.begin() + (rx_.size() - 512));
  for (;;) {
    std::vector<uint8_t> f;
    uint8_t bad_len = 0, calc = 0, wire_crc = 0;
    std::vector<uint8_t> bad_frame;
    auto st = nibe::extract_frame(rx_, &f, &bad_len, &calc, &wire_crc, &bad_frame);
    if (st == nibe::FrameStatus::NEED_MORE) break;
    if (st == nibe::FrameStatus::BAD_LEN) {
      ESP_LOGW("wire", "DROP LEN>128: %02X", bad_len);
      continue;
    }
    if (st == nibe::FrameStatus::BAD_CRC) {
      ESP_LOGW("wire", "CRC FAIL: %s (calc=%02X wire=%02X)",
               hw_hex(bad_frame.data(), bad_frame.size()).c_str(), calc, wire_crc);
      continue;
    }
    if (wire_debug_enabled_()) {
      ESP_LOGD("wire", "RX: %s", hw_hex(f.data(), f.size()).c_str());
    }
    on_frame_(f.data(), f.size());
  }
  return;
  }
  uint8_t b;
  while (available()) { read_byte(&b); mrx_.push_back(b); }
  if (mrx_.size() > 256) mrx_.erase(mrx_.begin(), mrx_.begin() + (mrx_.size() - 256));
  for (;;) {
    if (!pending_ || mrx_.empty()) break;
    if (mrx_[0] != modbus_addr_) { mrx_.erase(mrx_.begin()); continue; }
    if (mrx_.size() >= 5 && mrx_[1] == (uint8_t)(pending_fc_ | 0x80)) {
      if (mrx_.size() < 5) break;
      std::vector<uint8_t> f(mrx_.begin(), mrx_.begin() + 5);
      mrx_.erase(mrx_.begin(), mrx_.begin() + 5);
      on_modbus_frame_(f.data(), f.size());
      break;
    }
    size_t need = 0;
    if (pending_fc_ == 3 || pending_fc_ == 4 || pending_fc_ == 1 || pending_fc_ == 2)
      need = (size_t) 3 + 2 * pending_cnt_ + 2;
    else if (pending_fc_ == 6 || pending_fc_ == 16)
      need = 8;
    else break;
    if (mrx_.size() < need) break;
    std::vector<uint8_t> f(mrx_.begin(), mrx_.begin() + need);
    mrx_.erase(mrx_.begin(), mrx_.begin() + need);
    on_modbus_frame_(f.data(), f.size());
    break;
  }
  uint32_t now = millis();
  if (now - last_poll_ >= 5000) {  // ponytail: fixed 5s poll, no set_poll_interval yet
    last_poll_ = now;
    poll_one_();
  }
}
// crc16_modbus: standard Modbus CRC-16 (poly 0xA001, init 0xFFFF), mirrors modbus_rtu.py.
uint16_t HeatWhisperComponent::crc16_modbus(const uint8_t *d, size_t n) {
  uint16_t crc = 0xFFFF;
  for (size_t i = 0; i < n; i++) {
    crc ^= d[i];
    for (int b = 0; b < 8; b++) crc = (crc & 1) ? (uint16_t)((crc >> 1) ^ 0xA001) : (uint16_t)(crc >> 1);
  }
  return crc;
}
uint8_t HeatWhisperComponent::write_fc_for_model_() const {
  for (uint8_t i = 0; i < HW_TRANSPORTS_N; i++) {
    uint8_t mi = HW_TRANSPORTS[i].model_idx;
    if (mi < HW_MODELS_N && model_ == HW_MODELS[mi].name) return HW_TRANSPORTS[i].write_fc;
  }
  return 6;
}
// decode_modbus_: BE words -> float, mirrors modbus_rtu.decode_be (factor/sign/CDAB);
// corrupt min/max guard included. Error return, no assert.
bool HeatWhisperComponent::decode_modbus_(uint16_t addr, const uint16_t *words, uint8_t nwords,
                                          float *out) const {
  if (words == nullptr || out == nullptr || nwords == 0) return false;
  const HwMeta *reg = meta_for(addr);
  if (reg == nullptr) return false;
  bool wide = (reg->size == HW_U32 || reg->size == HW_S32);
  float f = reg->factor ? (float) reg->factor : 1.0f;
  float v;
  if (!wide) {
    if (nwords < 1) return false;
    uint16_t w = words[0];
    if (reg->size == HW_S16) {
      v = (float)((w >= 32768) ? (int32_t) w - 65536 : (int32_t) w) / f;
    } else if (reg->size == HW_S8) {
      v = (float)(int8_t)(w & 0xFF) / f;
    } else if (reg->size == HW_U8) {
      v = (float)(w & 0xFF) / f;
    } else {
      v = (float) w / f;
    }
  } else {
    if (nwords < 2) return false;
    uint16_t hi = words[0], lo = words[1];
    if (reg->wo == 1) { uint16_t t = hi; hi = lo; lo = t; }  // CDAB
    uint32_t u = ((uint32_t) hi << 16) | lo;
    v = (reg->size == HW_S32) ? (float)(int32_t) u / f : (float) u / f;
  }
  if ((reg->min != 0 || reg->max != 0) && reg->factor &&  // corrupt -> skip, matches reference
      (v > (float) reg->max / f || v < (float) reg->min / f))
    return false;
  *out = v;
  return true;
}
void HeatWhisperComponent::poll_one_() {
  if (pending_) {  // timeout: previous request unanswered
    if (++retry_ >= 3) {
      pending_ = false;
      retry_ = 0;
      if (pending_fc_ == 6 || pending_fc_ == 16) {
        if (!writes_.empty()) writes_.pop_failed();  // drop failing write
        {
          HW_STATE_LOCK();
          write_status_.begin(pending_addr_);
          write_status_.failed();
        }
        publish_write_diagnostics_();
      } else if (!polled_.empty()) {
        poll_idx_++;
      }
    } else {
      pending_ = false;  // retry same target below
    }
  }
  if (!writes_.empty()) {
    auto w = writes_.front();
    if (!register_write_allowed(w.addr)) {
      {
        HW_STATE_LOCK();
        write_status_.begin(w.addr, w.raw, w.dedupe);
        write_status_.failed();
      }
      writes_.pop_failed();
      publish_write_diagnostics_();
      retry_ = 0;
      ESP_LOGW("heatwhisper", "Dropping unauthorized write addr %u before Modbus transmission", w.addr);
      return;
    }
    if (pending_fc_ != 6 && pending_fc_ != 16) retry_ = 0;  // fresh budget after read timeout
    const HwMeta *reg = meta_for(w.addr);
    bool wide = (reg != nullptr && (reg->size == HW_U32 || reg->size == HW_S32));
    uint8_t fc = write_fc_for_model_();
    if (wide) fc = 16;  // FC06 cannot write 2 regs; MODBUS40 (16) never emits FC06
    uint16_t wire = w.addr - 1;
    {
      HW_STATE_LOCK();
      write_status_.begin(w.addr, w.raw, w.dedupe);
    }
    if (fc == 6 && !wide) {
      uint8_t o[8] = {modbus_addr_, 6, (uint8_t)(wire >> 8), (uint8_t) wire,
                      (uint8_t)((w.raw >> 8) & 0xFF), (uint8_t)(w.raw & 0xFF), 0, 0};
      uint16_t c = crc16_modbus(o, 6);
      o[6] = c & 0xFF;
      o[7] = c >> 8;
      pending_addr_ = w.addr;
      pending_fc_ = 6;
      pending_cnt_ = 1;
      pending_ = true;
      tx_(o, 8);
      {
        HW_STATE_LOCK();
        write_status_.sent(millis(), kWriteConfirmTimeoutMs);
      }
      publish_write_diagnostics_();
    } else {
      uint32_t u = (uint32_t) w.raw;
      uint16_t hi = wide ? (uint16_t)(u >> 16) : 0, lo = (uint16_t)(u & 0xFFFF), w0 = wide ? hi : lo;
      uint8_t cnt = wide ? 2 : 1;
      uint8_t o[13] = {modbus_addr_, 16, (uint8_t)(wire >> 8), (uint8_t) wire, 0, cnt, (uint8_t)(2 * cnt),
                       (uint8_t)(w0 >> 8), (uint8_t)(w0 & 0xFF), (uint8_t)(lo >> 8), (uint8_t)(lo & 0xFF), 0, 0};
      size_t n = (size_t) 7 + 2 * cnt;
      uint16_t c = crc16_modbus(o, n);
      o[n] = c & 0xFF;
      o[n + 1] = c >> 8;
      pending_addr_ = w.addr;
      pending_fc_ = 16;
      pending_cnt_ = cnt;
      pending_ = true;
      tx_(o, n + 2);
      {
        HW_STATE_LOCK();
        write_status_.sent(millis(), kWriteConfirmTimeoutMs);
      }
      publish_write_diagnostics_();
    }
    return;
  }
  if (polled_.empty()) return;
  // Note: write_fc_for_model_() / FC16 handles single-register writes only (no multi-register block writes).
  uint16_t addr = 0;
  const HwMeta *reg = nullptr;
  bool found = false;
  for (size_t tried = 0; tried < polled_.size(); tried++) {
    addr = polled_[poll_idx_ % polled_.size()];
    reg = meta_for(addr);
    if (reg != nullptr && (reg->fc == 1 || reg->fc == 2)) {
      ESP_LOGW("heatwhisper", "Skipping unsupported Modbus FC%02u read for register %u", reg->fc, addr);
      poll_idx_++;
      continue;
    }
    found = true;
    break;
  }
  if (!found) return;
  uint8_t fc = (reg != nullptr && reg->fc == 4) ? 4 : 3;
  uint8_t cnt = (reg != nullptr && (reg->size == HW_U32 || reg->size == HW_S32)) ? 2 : 1;
  uint16_t wire = addr - 1;
  uint8_t o[8] = {modbus_addr_, fc, (uint8_t)(wire >> 8), (uint8_t) wire, 0, cnt, 0, 0};
  uint16_t c = crc16_modbus(o, 6);
  o[6] = c & 0xFF;
  o[7] = c >> 8;
  pending_addr_ = addr;
  pending_fc_ = fc;
  pending_cnt_ = cnt;
  pending_ = true;
  tx_(o, 8);
}
void HeatWhisperComponent::on_modbus_frame_(const uint8_t *f, size_t n) {
  if (!pending_ || f == nullptr || n < 5) return;
  if (f[0] != modbus_addr_) return;  // not ours; keep pending for timeout path
  auto fail_ = [&]() {
    if (++retry_ >= 3) {
      retry_ = 0;
      pending_ = false;
      if (pending_fc_ == 6 || pending_fc_ == 16) {
        if (!writes_.empty()) {
          {
            HW_STATE_LOCK();
            write_status_.begin(pending_addr_);
            write_status_.failed();
          }
          writes_.pop_failed();
          publish_write_diagnostics_();
        }
      } else if (!polled_.empty()) {
        poll_idx_++;
      } else {
        pending_ = false;
      }
    } else {
      pending_ = false;  // retry same target next poll
    }
  };
  if (f[1] == (uint8_t)(pending_fc_ | 0x80)) {  // exception response
    if (n >= 5 && crc16_modbus(f, 3) == (uint16_t)(f[3] | (f[4] << 8))) fail_();
    return;
  }
  if (f[1] != pending_fc_) return;  // not our response; keep pending
  if (pending_fc_ == 3 || pending_fc_ == 4 || pending_fc_ == 1 || pending_fc_ == 2) {
    uint8_t want = (uint8_t)(2 * pending_cnt_);
    if (n != (size_t) 3 + want + 2 || f[2] != want) { fail_(); return; }
    if (crc16_modbus(f, n - 2) != (uint16_t)(f[n - 2] | (f[n - 1] << 8))) { fail_(); return; }
    uint16_t words[2] = {0, 0};
    for (uint8_t i = 0; i < pending_cnt_ && i < 2; i++)
      words[i] = (uint16_t)((f[3 + 2 * i] << 8) | f[4 + 2 * i]);
    float v;
    if (!decode_modbus_(pending_addr_, words, pending_cnt_, &v)) { fail_(); return; }
    record_bus_success_();
    uint16_t addr = pending_addr_;
    pending_ = false;
    retry_ = 0;
    if (!polled_.empty()) poll_idx_++;
    on_value(addr, v);
  } else if (pending_fc_ == 6 || pending_fc_ == 16) {
    if (n != 8) { fail_(); return; }
    if (crc16_modbus(f, n - 2) != (uint16_t)(f[n - 2] | (f[n - 1] << 8))) { fail_(); return; }
    uint16_t wire = pending_addr_ - 1;
    if (writes_.empty() || writes_.front().addr != pending_addr_) { fail_(); return; }
    const WriteRequest &write = writes_.front();
    bool echoed = pending_fc_ == 6
                      ? (f[4] == ((write.raw >> 8) & 0xFF) && f[5] == (write.raw & 0xFF))
                      : (f[4] == 0 && f[5] == pending_cnt_);
    if (f[2] != (wire >> 8) || f[3] != (wire & 0xFF) || !echoed) { fail_(); return; }
    record_bus_success_();
    // Retarget the diagnostic to the write this ACK actually completed.
    uint32_t now_ms = millis();
    {
      HW_STATE_LOCK();
      write_status_.begin(pending_addr_, write.raw, write.dedupe);
      write_status_.sent(now_ms, kWriteConfirmTimeoutMs);
      write_status_.accepted(now_ms, kWriteConfirmTimeoutMs);
    }
    publish_write_diagnostics_();
    writes_.pop_sent();
    pending_ = false;
    retry_ = 0;
  }
}
void HeatWhisperComponent::push_priority_poll_(uint16_t addr) {
  for (uint16_t a : priority_polls_)
    if (a == addr) return;
  if (priority_polls_.size() >= 4) priority_polls_.pop_front();
  priority_polls_.push_back(addr);
}
void HeatWhisperComponent::on_frame_(const uint8_t *f, uint8_t n) {
  if (f != nullptr && f[2] == kModbus40Addr) {
    HW_STATE_LOCK();
    modbus40_seen_ = true;
  }
  if (f[2] == kModbus40Addr && f[3] == 0x69 && f[4] == 0x00) {
    if (!priority_polls_.empty()) {
      uint16_t addr = priority_polls_.front();
      priority_polls_.pop_front();
      uint8_t o[6];
      nibe::encode_poll(addr, o);
      tx_(o, 6);
    } else if (!polled_.empty()) {
      uint16_t addr = polled_[poll_idx_ % polled_.size()];
      poll_idx_ = (poll_idx_ + 1) % polled_.size();
      uint8_t o[6];
      nibe::encode_poll(addr, o);
      tx_(o, 6);
    } else {
      uint8_t empty_poll[4] = {0xC0, 0x69, 0x00, 0xA9};
      tx_(empty_poll, 4);
    }
  } else if (f[2] == kModbus40Addr && f[3] == 0x6B && f[4] == 0x00) {
    {
      HW_STATE_LOCK();
      modbus40_seen_ = true;
    }
    if (!writes_.empty()) {
      auto w = writes_.front();
      if (!register_write_allowed(w.addr)) {
        {
          HW_STATE_LOCK();
          write_status_.begin(w.addr, w.raw, w.dedupe);
          write_status_.failed();
        }
        writes_.pop_failed();
        publish_write_diagnostics_();
        ESP_LOGW("heatwhisper", "Dropping unauthorized write addr %u before NIBE transmission", w.addr);
        send_ack_();
        return;
      }
      {
        HW_STATE_LOCK();
        write_status_.begin(w.addr, w.raw, w.dedupe);
      }
      writes_.pop_sent();
      uint8_t o[10];
      nibe::encode_write(w.addr, w.raw, o);
      tx_(o, 10);
      push_priority_poll_(w.addr);
      {
        HW_STATE_LOCK();
        write_status_.sent(millis(), kWriteConfirmTimeoutMs);
      }
      publish_write_diagnostics_();
    } else send_ack_();
  } else if (f[3] == 0x68 || f[3] == 0x6A || f[3] == 0x62 || f[3] == 0x6D) {
    if (f[2] != kModbus40Addr) return;
    send_ack_();
    if (f[3] == 0x6D) {
      std::string announced = nibe::parse_model(f, n);
      if (!announced.empty()) {
        std::string prev_cur;
        {
          HW_STATE_LOCK();
          model_ = announced;
          prev_cur = active_model_ != nullptr ? active_model_->name : "";
        }
        if (fallback_entities_) {
          bool known = activate_model_(model_);  // picker/grant metadata advances; fallback entities stay read-only
          if (known) refresh_saved_selection_();
          if (!prev_cur.empty() && model_ != prev_cur) revoke_control_grant();
          else (void) security_mode();  // confirm or invalidate a grant once the model becomes known
          bool saved = save_mode(0, model_.c_str());
          if (known && saved && !pending_model_reboot_) {
            pending_model_reboot_ = true;
            model_detected_ms_ = millis();
            ESP_LOGW("heatwhisper", "Detected NIBE model %s; rebooting shortly to expose model sensors",
                     model_.c_str());
          }
        } else if (model_ != prev_cur) {
          // Fail closed: model-specific entities keep their original metadata
          // until a reboot reloads the newly persisted model.
          {
            HW_STATE_LOCK();
            model_reboot_required_ = true;
          }
          revoke_control_grant();
          ESP_LOGW("heatwhisper", "Model changed %s -> %s; writes disabled until reboot",
                   prev_cur.c_str(), model_.c_str());
          save_mode(0, model_.c_str());
        } else {
          save_mode(0, model_.c_str());
        }
      }
    } else {
      if (nibe::decode_data_frame(
              f, n, [this](uint16_t addr) { return this->meta_for(addr); },
              [this](uint16_t addr, float v) { this->on_value(addr, v); })) {
        record_bus_success_();
        maybe_reset_ota_alarm_();
      }
    }
  } else if (f[3] == 0x6C && f[2] == kModbus40Addr) {
    send_ack_();
    if (n >= 7 && f[4] >= 1) {
      uint16_t waddr = 0;
      {
        HW_STATE_LOCK();
        if (f[5] != 0) {
          write_status_.accepted(millis(), kWriteConfirmTimeoutMs);
        } else {
          waddr = write_status_.addr();
          write_status_.failed();
        }
      }
      if (f[5] == 0) {
        ESP_LOGW("heatwhisper", "Pump rejected 0x6B write (0x6C status=0x00) for addr %u",
                 (unsigned) waddr);
      }
      publish_write_diagnostics_();
    }
    return;
  } else if (f[3] == 0xEE && f[2] == kModbus40Addr) {
    uint8_t r[7];
    nibe::build_modbus40_version(r);  // MODBUS40 v10 accessory version == C0 EE 03 0A 00 01 26
    tx_(r, 7);
    return;
  } else if (f[2] == kModbus40Addr) {
    send_ack_();
  }
}
void HeatWhisperComponent::set_poll_registers(const std::vector<uint16_t> &addrs) {
  for (uint16_t a : addrs) ensure_polled(a);
}
void HeatWhisperComponent::ensure_polled(uint16_t addr) {
  for (uint16_t a : polled_)
    if (a == addr) return;
  polled_.push_back(addr);
}
void HeatWhisperComponent::on_value(uint16_t addr, float v) {
  if (std::isnan(v)) {
    for (auto *s : sensors_) {
      if (s->get_register() == addr) {
        s->publish_state(NAN);
        if (!std::isnan(s->state)) s->internal_send_state_to_frontend(NAN);
      }
    }
    return;
  }
  const HwMeta *meta = meta_for(addr);
  float f = (meta != nullptr && meta->factor) ? (float) meta->factor : 1.0f;
  int32_t raw = (int32_t) std::lround(v * f);
  if (addr == 45001) last_alarm_raw_ = raw;
  writes_.record_known(addr, raw);
  {
    HW_STATE_LOCK();
    write_status_.confirmed(addr, raw);
  }
  publish_write_diagnostics_();
  for (auto *s : sensors_) {
    if (s->get_register() == addr) {
      bool was_unavailable = std::isnan(s->state);
      s->publish_state(v);
      if (was_unavailable && std::isnan(s->state)) s->internal_send_state_to_frontend(v);
    }
  }
  for (auto *n : numbers_)
    if (n->get_register() == addr) n->publish_state(v);
  for (auto *sw : switches_)
    if (sw->get_register() == addr) sw->publish_state(v != 0);
  for (auto *sel : selects_)
    if (sel->get_register() == addr) sel->publish_raw(raw);
}
void HeatWhisperSelect::set_labels(const std::vector<std::string> &labels) {
  labels_ = labels;  // ponytail: fill before set_options; realloc would dangle traits pointers
  esphome::FixedVector<const char *> opts;
  opts.init(labels_.size());
  for (auto &l : labels_) opts.push_back(l.c_str());
  this->traits.set_options(opts);
}
void HeatWhisperSelect::publish_raw(int32_t raw) {
  for (size_t i = 0; i < raws_.size(); i++)
    if (raws_[i] == raw) { publish_state(i); return; }
  // unknown raws skipped
}
void HeatWhisperSelect::control(const std::string &value) {
  if (parent_ == nullptr) return;
  auto idx = this->index_of(value);
  if (idx.has_value() && idx.value() < raws_.size()) {
    parent_->queue_write(addr_, raws_[idx.value()]);
  }
}
void HeatWhisperSwitch::write_state(bool state) {
  if (parent_ == nullptr) return;
  parent_->queue_write(addr_, state ? 1 : 0);
}
void HeatWhisperPickerUnlockSwitch::write_state(bool state) {
  if (parent_ != nullptr) parent_->set_picker_unlocked(state);
}
void HeatWhisperOtaUnlockSwitch::write_state(bool state) {
  if (parent_ != nullptr) parent_->set_ota_upload_unlocked(state);
}
void HeatWhisperAlarmResetButton::press_action() {
  if (parent_ != nullptr) parent_->request_alarm_reset();
}
bool HeatWhisperComponent::ota_upload_supported() const {
#ifdef HW_HAS_WEB_OTA
  return security_profile_ == SecurityProfile::UNIVERSAL;
#else
  return false;
#endif
}
void HeatWhisperComponent::set_ota_upload_unlocked(bool unlocked) {
  if (!ota_upload_supported()) {
    unlocked = false;
  }
  if (unlocked && !api_provisioned()) {
    ESP_LOGW("heatwhisper", "Refusing firmware upload unlock while UNCLAIMED");
    unlocked = false;
  }
  ota_upload_unlocked_.store(unlocked);
  if (unlocked) {
    ota_unlock_ms_ = millis();
    ESP_LOGW("heatwhisper", "Firmware upload unlocked for 5 minutes via Home Assistant");
  }
  if (ota_unlock_switch_ != nullptr) {
    ota_unlock_switch_->publish_state(unlocked);
  }
}
void HeatWhisperNumber::control(float value) {
  if (parent_ == nullptr) return;
  float v = value;
  int32_t raw;
  const HwMeta *reg = parent_->meta_for(addr_);
  if (reg != nullptr) {
    raw = safety::clamp_raw_from_float(value, reg->factor, reg->size, reg->min, reg->max, &v);
  } else {
    raw = (int32_t) std::lround(v);  // unknown register: factor 1
  }
  parent_->queue_write(addr_, raw);
}
// Register picker web UI (Task 4). Implementations live here (not picker.h)
// so the JSON builder can reuse base_name_for + catalog tables directly.
#if defined(USE_NETWORK) && !defined(USE_ZEPHYR)
// ponytail: dependency-free page; fetch JSON, render checkboxes, POST addrs CSV back.
static const char HW_PICKER_HTML[] = R"HTML(<!doctype html><html><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1"><title>HeatWhisper registers</title>
<style>
:root{--bg:#f6f7f9;--card:#fff;--fg:#1c2430;--mut:#5b6676;--bdr:#d8dee6;--acc:#1456a0;--ok-bg:#eef6ee;--ok-fg:#1f5e24;--warn-bg:#fff8e1;--warn-bdr:#d39e00;--hi-bg:#fdeaea;--hi-bdr:#c62828;--b0-bg:#eef4ee;--b0-fg:#2b6a2b;--b1-bg:#e6f0ff;--b1-fg:#1456a0;--b2-bg:#fff3cd;--b2-fg:#856404;--b3-bg:#fde2e2;--b3-fg:#a01414;--in-bg:#fff;--bar-bg:rgba(255,255,255,.96)}
@media(prefers-color-scheme:dark){:root{--bg:#12161c;--card:#1a2029;--fg:#e6ebf2;--mut:#9aa5b5;--bdr:#2c3543;--acc:#5fa4ff;--ok-bg:#182b1b;--ok-fg:#8ad492;--warn-bg:#2c2510;--warn-bdr:#c99700;--hi-bg:#33181a;--hi-bdr:#e05252;--b0-bg:#1a2d1c;--b0-fg:#8ad492;--b1-bg:#172842;--b1-fg:#86b7ff;--b2-bg:#332a10;--b2-fg:#f0c659;--b3-bg:#381b1e;--b3-fg:#ff8a8a;--in-bg:#12161c;--bar-bg:rgba(26,32,41,.96)}}
*{box-sizing:border-box}
body{font-family:system-ui,-apple-system,sans-serif;background:var(--bg);color:var(--fg);max-width:66em;margin:0 auto;padding:1em .75em 5.5em}
h1{font-size:1.35em;margin:0}
.top{display:flex;flex-wrap:wrap;gap:.6em;justify-content:space-between;align-items:center;margin-bottom:.6em}
.k{color:var(--mut);font-size:.84em}
.card{background:var(--card);border:1px solid var(--bdr);border-radius:8px;padding:.75em .9em;margin:.65em 0}
.steps{display:grid;grid-template-columns:repeat(3,minmax(0,1fr));gap:.45em;margin:.65em 0}
.step{background:var(--card);border:1px solid var(--bdr);border-radius:6px;padding:.45em .6em;font-size:.84em;color:var(--mut)}
.step.act{border-color:var(--acc);color:var(--fg);font-weight:600}
.step.done{background:var(--ok-bg);border-color:var(--ok-fg);color:var(--ok-fg)}
#secbanner{background:var(--b1-bg);border-left:4px solid var(--acc);border-radius:4px;padding:.55em .75em;margin:.6em 0;font-size:.9em}
#secbanner.locked{background:var(--warn-bg);border-left-color:var(--warn-bdr)}
#mbanner{display:none;background:var(--warn-bg);border-left:4px solid var(--warn-bdr);border-radius:4px;padding:.55em .75em;margin:.6em 0;font-size:.9em}
#warn{display:none;background:var(--warn-bg);border-left:4px solid var(--warn-bdr);border-radius:4px;padding:.55em .75em;margin:.6em 0;font-size:.88em}
#warn.hi{background:var(--hi-bg);border-left-color:var(--hi-bdr)}
.row{display:flex;flex-wrap:wrap;gap:.5em;align-items:center}
.presets{display:flex;flex-wrap:wrap;gap:.45em;margin-bottom:.55em}
input,select,button{font:inherit;padding:.36em .6em;border:1px solid var(--bdr);border-radius:5px;background:var(--in-bg);color:var(--fg)}
button{cursor:pointer;font-weight:500}
button.pri{background:var(--acc);border-color:var(--acc);color:#fff}
button:disabled,input:disabled,select:disabled{opacity:.52;cursor:not-allowed}
ul#list{margin:.5em 0 0;padding:0}
#list li{list-style:none;padding:.38em .2em;border-bottom:1px solid var(--bdr);display:flex;flex-wrap:wrap;align-items:center;gap:.35em}
#list li:last-child{border-bottom:none}
.b{display:inline-block;padding:.08em .4em;border-radius:4px;font-size:.74em;font-weight:600;vertical-align:middle}
.b0{background:var(--b0-bg);color:var(--b0-fg)}.b1{background:var(--b1-bg);color:var(--b1-fg)}.b2{background:var(--b2-bg);color:var(--b2-fg)}.b3{background:var(--b3-bg);color:var(--b3-fg)}.bu{border:1px solid var(--b3-fg);color:var(--b3-fg);background:transparent}
.rng{color:var(--mut);font-size:.82em;margin-left:.2em}
.ro{margin-left:auto;font-size:.85em;color:var(--mut);white-space:nowrap}
.rw-warn{color:var(--b3-fg);font-size:.8em;width:100%}
#otabox{border-top:1px solid var(--bdr);margin-top:.7em;padding-top:.65em}
details summary{cursor:pointer;font-weight:600;padding:.2em 0}
#savebar{position:sticky;bottom:0;z-index:10;background:var(--bar-bg);backdrop-filter:blur(4px);border:1px solid var(--bdr);border-radius:8px;padding:.6em .85em;margin-top:.8em;display:flex;flex-wrap:wrap;gap:.6em;align-items:center;box-shadow:0 -2px 10px rgba(0,0,0,.08)}
#bcount.over{color:var(--b3-fg);font-weight:700}
#dirty{display:none;background:var(--warn-bg);color:var(--b2-fg);border:1px solid var(--warn-bdr);border-radius:4px;padding:.1em .45em;font-size:.78em;font-weight:600}
@media(max-width:640px){.steps{grid-template-columns:1fr}.ro{margin-left:0}#q{width:100%}}
</style></head><body>
<div class="top"><div><h1>HeatWhisper register picker</h1><div id="note" class="k">Loading&hellip;</div></div>
<div class="row"><button id="refbtn" type="button">Refresh status</button><span id="refmsg" class="k"></span></div></div>
<div class="steps" id="steps"><div class="step" id="st1">1. Unlock in HA</div><div class="step" id="st2">2. Configure / Enable Control</div><div class="step" id="st3">3. Restart HeatWhisper in HA</div></div>
<div id="secbanner"></div>
<div id="mbanner"></div>
<div id="ctlbox" class="card"><strong>Heat Pump Control</strong> <span id="ctlstate" class="k"></span>
<p id="ctlenwrap"><label><input type="checkbox" id="ctlchk"> I confirm the active model/protocol above and want to enable writable pump controls</label>
<button id="ctlgo" type="button">Enable Heat Pump Control</button></p>
<p id="ctldiswrap" style="display:none"><button id="ctloff" type="button">Disable Pump Control</button></p>
<div id="ctlmsg" class="k"></div></div>
<div class="card">
<div class="presets"><button id="predef" type="button">Defaults (17 sensors)</button><button id="preopt" type="button">Smart Optimizer Essentials</button></div>
<div id="ronote" class="k" style="display:none">Writable needs control — enable Heat Pump Control above, then restart, to edit Read-only checkboxes.</div>
<div class="row"><input id="q" placeholder="Filter by address or name&hellip;" size="28">
<select id="tf"><option value="-1">All tiers</option><option value="0">Read-only sensors</option><option value="1">Standard controls</option><option value="2">Advanced / installer</option><option value="3">High risk</option></select>
<label><input type="checkbox" id="eo"> enabled only</label>
<label><input type="checkbox" id="adv"> show advanced / installer &amp; high-risk</label>
<span id="count" class="k"></span></div>
<ul id="list"></ul>
<div id="warn"></div>
</div>
<details id="maint" class="card"><summary>Device &amp; Maintenance</summary>
<p class="row">Pump model: <select id="nm"></select> <button id="nmgo" type="button">Set model</button> <button id="nmauto" type="button">Autodetect</button> <span id="nmmsg" class="k"></span></p>
<p class="k">Pump menu 5.2: Modbus ON, all RMU systems OFF &mdash; the bridge emulates MODBUS40 (0x20). <span id="rmumsg"></span></p>
<p><button id="rst" type="button">Reset pump alarm (45171, native NIBE only)</button> <span id="rstmsg" class="k"></span></p>
<details id="mdet"><summary>Modbus-RTU setup (advanced)</summary>
<p class="row"><select id="mm"></select> <button id="mgo" type="button">Detect &amp; save</button>
<button id="mnibe" type="button">Back to NIBE</button> <span id="mmsg" class="k"></span></p></details>
<div id="otabox" style="display:none"><strong>Custom Firmware Upload (.ota.bin)</strong> <span id="otastate" class="k"></span>
<p class="row"><input type="file" id="otafile" accept=".bin"> <button id="otago" type="button">Upload firmware</button> <span id="otamsg" class="k"></span></p></div>
</details>
<div id="savebar"><strong id="bcount">0 / 50 selected</strong><span id="dirty">Unsaved changes</span><button id="save" class="pri" type="button">Save selection</button><span id="msg" class="k"></span></div>
<script>
const $=id=>document.getElementById(id);
const Q=$('q'),E=$('eo'),L=$('list'),C=$('count'),N=$('note'),M=$('msg'),S=$('save'),
TF=$('tf'),ADV=$('adv'),W=$('warn'),SB=$('secbanner'),CS=$('ctlstate'),CEW=$('ctlenwrap'),
CDW=$('ctldiswrap'),CC=$('ctlchk'),CG=$('ctlgo'),CO=$('ctloff'),CM=$('ctlmsg'),
OB=$('otabox'),OS=$('otastate'),OF=$('otafile'),OG=$('otago'),OM=$('otamsg'),
MM=$('mm'),MG=$('mgo'),MN=$('mnibe'),GM=$('mmsg'),DET=$('mdet'),BAN=$('mbanner'),
RN=$('rmumsg'),NM=$('nm'),NMG=$('nmgo'),NMA=$('nmauto'),NMM=$('nmmsg'),
RST=$('rst'),RSTM=$('rstmsg'),MAINT=$('maint'),BC=$('bcount'),DIRTY=$('dirty'),
RB=$('refbtn'),RM=$('refmsg'),PD=$('predef'),PO=$('preopt'),
ST1=$('st1'),ST2=$('st2'),ST3=$('st3'),RNO=$('ronote');
const TL=['Read-only','Control','Installer','High Risk'];
const DEFS=[40004,40008,40012,40013,40014,40033,43005,43009,43084,43086,45001,47011,47041,47370,47371,47387,48132];
const OPT=new Set([47011,47041,47370,47371,47387,48132]);
const HDRS={'Content-Type':'application/x-www-form-urlencoded','X-HeatWhisper-Request':'1'};
let regs=[],regMap=new Map(),curMeta=null,savedSnap='',needsRestart=false,qTimer=null;
function esc(s){return String(s).replace(/[&<>]/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;'}[c]));}
function fmtN(v,f){return f>1?Number((v/f).toFixed(2)):v;}
function snapSel(){return regs.filter(r=>r.en).map(r=>r.a+(r.tier>0&&r.ro?':r':'')).join(',');}
function isDirty(){return snapSel()!==savedSnap;}
function updateSteps(){
  const j=curMeta||{};
  const unlocked=!!j.picker_unlocked;
  const restart=needsRestart||!!j.control_pending_reboot||!!j.reboot_required;
  ST1.className='step '+(unlocked?'done':'act');
  ST2.className='step '+(unlocked?(restart?'done':'act'):'');
  ST3.className='step '+(restart?'act':'');
}
function updateBar(){
  let enN=0;
  for(const r of regs)if(r.en)enN++;
  BC.textContent=enN+' / 50 selected';
  BC.className=enN>50?'over':'';
  DIRTY.style.display=isDirty()?'inline-block':'none';
  if(S)S.disabled=!(curMeta&&curMeta.picker_unlocked)||enN>50;
  return enN;
}
function updateWarn(){
  const w=regs.filter(r=>r.en&&r.tier>0&&!r.ro);
  const hr=w.filter(r=>r.tier===3),un=w.filter(r=>r.uncl),ad=w.filter(r=>r.tier===2&&!r.uncl);
  if(!hr.length&&!un.length&&!ad.length){W.style.display='none';W.textContent='';W.className='';return;}
  W.style.display='block';
  W.className=(hr.length||un.length)?'hi':'';
  const p=[];
  if(hr.length)p.push(hr.length+' High Risk');
  if(un.length)p.push(un.length+' No-range (unclamped)');
  if(ad.length)p.push(ad.length+' Installer');
  W.textContent='Writable risk notice: '+p.join(', ')+' enabled as writable. Misuse can damage the heat pump or heating system. Check "Read-only (sensor)" on any row to monitor safely without write access.';
}
function roHtml(r){
  if(!(r.en&&r.tier>0))return '';
  const ctrlActive=curMeta&&curMeta.security_mode==='control';
  const dis=ctrlActive?'':' disabled title="Writable needs control — enable Heat Pump Control first"';
  return '<label class="ro"><input type="checkbox" class="roc" data-a="'+r.a+'"'+(r.ro?' checked':'')+dis+'> Read-only (sensor)</label>'+(r.uncl&&!r.ro?'<span class="rw-warn">(writable: no catalog range, uses integer bounds)</span>':'');
}
function rowHtml(r){
  const eff=(r.tier===0||r.ro)?'sensor':r.kind;
  const f=r.f||1;
  const rng=(r.min!==undefined&&r.max!==undefined)?'<span class="rng">['+fmtN(r.min,f)+'..'+fmtN(r.max,f)+']</span>':'';
  const bu=r.uncl?' <span class="b bu">No range</span>':'';
  return '<li data-a="'+r.a+'"><label><input type="checkbox" class="enc" data-a="'+r.a+'"'+(r.en?' checked':'')+'> <strong>'+r.a+'</strong> '+esc(r.t)+' <span class="k">'+esc(r.u)+rng+' <span class="effk">'+eff+'</span></span><span class="b b'+r.tier+'">'+TL[r.tier]+'</span>'+bu+'</label><span class="rowrap">'+roHtml(r)+'</span></li>';
}
function render(){
  const qt=Q.value.trim(),q=qt.toLowerCase(),eo=E.checked,adv=ADV.checked,tf=Number(TF.value);
  const exact=/^\d{4,5}$/.test(qt);
  let n=0,hid=0;
  const rows=[];
  for(const r of regs){
    const isAdv=r.tier>=2;
    const exactAddr=exact&&String(r.a)===qt;
    if(isAdv&&!adv&&!r.en&&!exactAddr)hid++;
    if(eo&&!r.en)continue;
    if(!adv&&isAdv&&!r.en&&!exactAddr)continue;
    if(tf>=0&&r.tier!==tf)continue;
    if(q&&!r.t.toLowerCase().includes(q)&&!String(r.a).includes(q))continue;
    n++;
    rows.push(rowHtml(r));
  }
  L.innerHTML=rows.join('');
  updateBar();
  C.textContent=n+'/'+regs.length+' shown'+(!adv&&hid?' ('+hid+' installer/high-risk hidden)':'');
  updateWarn();
}
function fmtList(arr){const m=arr.slice(0,12).map(r=>'  - '+r.a+' '+r.t);if(arr.length>12)m.push('  ...and '+(arr.length-12)+' more');return m.join('\n');}
function applyStatus(j,preserveEdits){
  curMeta=j;
  const keep=preserveEdits&&regs.length&&isDirty();
  if(!keep){
    regs=(j.addrs||[]).map(r=>Object.assign({},r,{en:!!r.en,ro:!!r.ro,uncl:!!r.uncl}));
    regMap=new Map();
    for(const r of regs)regMap.set(r.a,r);
    savedSnap=snapSel();
  }
  N.textContent=(j.model==null?'Waiting for pump announcement — showing defaults.':'Model: '+j.model+' ('+(j.proto||'nibe')+')')+(j.reboot_required?' — model changed; reboot required. Showing the frozen active model.':'');
  const sm=(j.security_mode||'unclaimed').toUpperCase(),unlocked=!!j.picker_unlocked;
  SB.className=unlocked?'':'locked';
  if(sm==='UNCLAIMED'){SB.textContent='UNCLAIMED — add HeatWhisper in Home Assistant to provision API encryption, then turn ON "Unlock Register Picker" to make changes.';}
  else if(!unlocked){SB.textContent=sm+' (locked) — turn ON "Unlock Register Picker" in Home Assistant to edit registers, change mode, or enable control (auto-locks after 15 min).';}
  else{SB.textContent=sm+' (unlocked for configuration) · Bus: '+(j.bus_healthy?'healthy':'stale')+' · Last write: '+(j.write_status||'none');}
  for(const b of [NMG,NMA,MG,MN,RST,CG,CO]){if(b)b.disabled=!unlocked;}
  if(j.ota_upload_supported){
    OB.style.display='block';
    const otaOpen=!!j.ota_upload_unlocked;
    if(OG)OG.disabled=!otaOpen;
    if(OF)OF.disabled=!otaOpen;
    OS.textContent=otaOpen?'(UNLOCKED for 5 min — one-shot auto-locks after upload)':'(locked — turn ON "Unlock Firmware Upload" in Home Assistant for 5 min)';
  }else{OB.style.display='none';}
  if(j.security_mode==='control'||j.control_pending_reboot){
    CEW.style.display='none';CDW.style.display='block';
    CS.textContent=j.control_pending_reboot?'(saved — press Restart HeatWhisper in Home Assistant to activate)':'(ACTIVE)';
  }else{
    CEW.style.display='block';CDW.style.display='none';
    CS.textContent=j.security_mode==='claimed'?'(read-only until enabled)':'(unclaimed — add in Home Assistant first)';
  }
  if(RNO){const ca=j.security_mode==='control';RNO.style.display=ca?'none':'block';}
  if(PO)PO.disabled=!(j.security_mode==='control');
  if(NM){NM.innerHTML=(j.models||[]).map(m=>'<option'+(m.m===(j.model||'F750')?' selected':'')+'>'+esc(m.m)+'</option>').join('');}
  MM.innerHTML=(j.modbus_models||[]).map(m=>'<option>'+esc(m)+'</option>').join('');
  if(j.runtime&&j.runtime.model)MM.value=j.runtime.model;
  const showModbus=!!j.experimental_models||j.proto==='modbus';
  DET.style.display=showModbus?'block':'none';
  if(j.reboot_required){BAN.style.display='block';BAN.textContent='Pump model changed after startup. Existing entities and picker rows remain on the frozen active model; reboot to rebuild for the new model.';}
  else if(j.suggest_modbus&&showModbus){BAN.style.display='block';DET.open=true;MAINT.open=true;
    BAN.textContent='No NIBE pump detected yet — fresh/unknown MODBUS40 installs must set protocol and model in YAML and flash.';}
  else{BAN.style.display='none';BAN.textContent='';}
  if(j.ota_upload_unlocked||j.reboot_required)MAINT.open=true;
  RN.textContent=j.modbus40_seen==1||j.modbus40_seen=='1'?'Pump is polling MODBUS40 (0x20) — reads/writes live.':'Pump has not polled 0x20 yet — enable Modbus in 5.2 (keep RMU OFF), then reboot.';
  updateSteps();
  if(!keep){render();}else{updateBar();}
  if(preserveEdits)RM.textContent=keep?'Status refreshed (unsaved edits preserved).':'Status refreshed.';
}
function loadStatus(preserveEdits){
  if(preserveEdits)RM.textContent='Refreshing…';
  fetch('?format=json').then(r=>r.json()).then(j=>applyStatus(j,preserveEdits)).catch(e=>{if(preserveEdits)RM.textContent='Refresh failed: '+e;});
}
L.onchange=e=>{
  const t=e.target;if(!t||!t.dataset||!t.dataset.a)return;
  const r=regMap.get(Number(t.dataset.a));if(!r)return;
  if(t.classList.contains('enc')){
    const was=r.en;r.en=t.checked;if(!was&&r.en&&r.tier>0)r.ro=!(curMeta&&curMeta.security_mode==='control')||!!r.uncl;
  }else if(t.classList.contains('roc')){
    if(t.disabled)return;
    if(r.tier>0)r.ro=t.checked;
  }else return;
  const li=t.closest('li');
  if(li){
    if(E.checked&&!r.en){li.remove();}
    else{
      const eff=li.querySelector('.effk'),rw=li.querySelector('.rowrap');
      if(eff)eff.textContent=(r.tier===0||r.ro)?'sensor':r.kind;
      if(rw)rw.innerHTML=roHtml(r);
    }
  }
  updateBar();updateWarn();
};
if(RB)RB.onclick=()=>loadStatus(true);
if(PD)PD.onclick=()=>{
  const ds=new Set(DEFS);
  for(const r of regs){
    r.en=ds.has(r.a);
    if(r.en&&r.tier>0)r.ro=true;
  }
  render();M.textContent='Applied Defaults preset — click Save selection to persist.';
};
if(PO)PO.onclick=()=>{
  for(const d of DEFS){
    const r=regMap.get(d);if(!r)continue;
    const was=r.en;r.en=true;
    if(OPT.has(d))r.ro=false;
    else if(d===43005||(!was&&r.tier>0))r.ro=true;
  }
  render();M.textContent='Applied Smart Optimizer Essentials preset — click Save selection to persist.';
};
if(OG){OG.onclick=()=>{
  if(!OF||!OF.files||!OF.files.length){OM.textContent='Choose a firmware.ota.bin file first.';return;}
  const f=OF.files[0];
  if(/\.factory\.bin$/i.test(f.name)){OM.textContent='Use firmware.ota.bin (not firmware.factory.bin) for OTA upload.';return;}
  if(!f.size){OM.textContent='File is empty.';return;}
  if(!confirm('Upload "'+f.name+'" ('+f.size+' bytes) and reboot HeatWhisper?'))return;
  OG.disabled=true;OF.disabled=true;OM.textContent='Uploading 0%...';
  const x=new XMLHttpRequest();
  x.open('POST','/heatwhisper/ota/upload');
  x.setRequestHeader('Content-Type','application/octet-stream');
  x.setRequestHeader('X-HeatWhisper-Request','1');
  x.upload.onprogress=e=>{if(e.lengthComputable)OM.textContent='Uploading '+Math.round(e.loaded*100/e.total)+'%...';};
  x.onload=()=>{
    OM.textContent=x.status===200?'Upload complete — HeatWhisper is rebooting...':'Upload failed ('+x.status+'): '+x.responseText;
    OF.value='';
    loadStatus(true);
  };
  x.onerror=()=>{OM.textContent='Upload failed (connection error). Refresh page.';};
  x.send(f);
};}
if(CG){CG.onclick=()=>{if(!CC.checked){CM.textContent='Tick the confirmation checkbox first.';return;}
  const j=curMeta||{};
  const protoCode=(j.proto==='modbus')?'1':'0';
  fetch('/heatwhisper/control/enable',{method:'POST',headers:HDRS,
  body:'model='+encodeURIComponent(j.model||'')+'&protocol='+protoCode+'&firmware='+encodeURIComponent(j.fw_version||'')})
  .then(async r=>{if(r.ok){needsRestart=true;updateSteps();CM.textContent='Control enabled — press "Restart HeatWhisper" in Home Assistant to activate.';loadStatus(true);}
  else{CM.textContent='Failed: '+await r.text();}})
  .catch(e=>{CM.textContent='Failed: '+e;});};}
if(CO){CO.onclick=()=>{fetch('/heatwhisper/control/disable',{method:'POST',headers:{'X-HeatWhisper-Request':'1'},body:''})
  .then(async r=>{if(r.ok){needsRestart=true;updateSteps();CM.textContent='Control disabled — press "Restart HeatWhisper" in Home Assistant to remove writable entities.';loadStatus(true);}
  else{CM.textContent='Failed: '+await r.text();}})
  .catch(e=>{CM.textContent='Failed: '+e;});};}
function mpost(b,ok,targetEl){
  const out=targetEl||GM;
  fetch('/heatwhisper/registers/mode',{method:'POST',headers:HDRS,body:b})
  .then(async r=>{if(r.ok){needsRestart=true;updateSteps();out.textContent=ok;}else{out.textContent='Save failed: '+await r.text();}})
  .catch(e=>{out.textContent='Save failed: '+e;});
}
if(NMG)NMG.onclick=()=>mpost('mode=nibe&model='+encodeURIComponent(NM.value),'Saved model. Press Restart HeatWhisper in Home Assistant to apply.',NMM);
if(NMA)NMA.onclick=()=>mpost('mode=nibe&model=','Reset to autodetect. Press Restart HeatWhisper in Home Assistant to apply.',NMM);
if(MG)MG.onclick=()=>mpost('mode=modbus&model='+encodeURIComponent(MM.value),'Saved. Press Restart HeatWhisper in Home Assistant to apply — values should appear within ~30s.',GM);
if(MN)MN.onclick=()=>mpost('mode=nibe','Saved. Press Restart HeatWhisper in Home Assistant to apply.',GM);
if(RST)RST.onclick=()=>{fetch('/heatwhisper/reset_alarm',{method:'POST',headers:{'X-HeatWhisper-Request':'1'},body:''}).then(async r=>{RSTM.textContent=r.ok?'Alarm reset queued.':'Failed: '+await r.text();}).catch(e=>{RSTM.textContent='Failed: '+e;});};
S.onclick=()=>{
  const sel=regs.filter(r=>r.en);
  if(sel.length>50){M.textContent='Too many registers selected ('+sel.length+'/50 max).';return;}
  const wr=sel.filter(r=>r.tier>0&&!r.ro),hr=wr.filter(r=>r.tier===3),un=wr.filter(r=>r.uncl),ad=wr.filter(r=>r.tier===2&&!r.uncl);
  if(hr.length||un.length||ad.length){
    const parts=['You are enabling writable registers that can change heat pump settings:'];
    if(hr.length)parts.push('\nHIGH RISK ('+hr.length+') — misuse can damage equipment, underfloor piping, or disable safety/Legionella/fuse limits:\n'+fmtList(hr));
    if(un.length)parts.push('\nNO CATALOG RANGE ('+un.length+') — firmware falls back to raw integer type bounds:\n'+fmtList(un));
    if(ad.length)parts.push('\nINSTALLER / ADVANCED ('+ad.length+') — verify against your pump manual:\n'+fmtList(ad));
    parts.push('\nTip: tick "Read-only (sensor)" on any row to monitor safely without writes.\n\nProceed and save?');
    if(!confirm(parts.join('\n')))return;
  }
  const a=sel.map(r=>r.a+(r.tier>0&&r.ro?':r':'')).join(',');
  fetch('/heatwhisper/registers/save',{method:'POST',headers:HDRS,body:'addrs='+encodeURIComponent(a)})
  .then(async r=>{if(r.ok){savedSnap=a;needsRestart=true;updateBar();updateSteps();M.textContent='Saved. Press Restart HeatWhisper in Home Assistant to apply.';}
  else{M.textContent='Save failed: '+await r.text();}})
  .catch(e=>{M.textContent='Save failed: '+e;});
};
Q.oninput=()=>{clearTimeout(qTimer);qTimer=setTimeout(render,120);};
E.onchange=render;
TF.onchange=()=>{if(Number(TF.value)>=2)ADV.checked=true;render();};
ADV.onchange=()=>{if(!ADV.checked&&Number(TF.value)>=2)TF.value='-1';render();};
loadStatus(false);
</script></body></html>)HTML";
bool HeatWhisperPickerHandler::canHandle(AsyncWebServerRequest *request) const {
#ifdef USE_ESP32
  char url_buf[AsyncWebServerRequest::URL_BUF_SIZE];
  StringRef url = request->url_to(url_buf);
#else
  const auto &url = request->url();
#endif
  auto m = request->method();
  return (m == HTTP_GET && (url == ESPHOME_F("/") || url == ESPHOME_F("/heatwhisper/registers"))) ||
         (m == HTTP_POST && url == ESPHOME_F("/heatwhisper/registers/save")) ||
         (m == HTTP_POST && url == ESPHOME_F("/heatwhisper/registers/mode")) ||
         (m == HTTP_POST && url == ESPHOME_F("/heatwhisper/control/enable")) ||
         (m == HTTP_POST && url == ESPHOME_F("/heatwhisper/control/disable")) ||
         (m == HTTP_POST && url == ESPHOME_F("/heatwhisper/reset_alarm")) ||
         (m == HTTP_POST && url == ESPHOME_F("/heatwhisper/ota/upload"));
}
static bool req_header_value_(AsyncWebServerRequest *request, const char *name, std::string *out) {
  if (request == nullptr || name == nullptr || out == nullptr) return false;
#ifdef USE_ESP32
  auto val = request->get_header(name);
  if (!val.has_value()) return false;
  *out = std::move(val.value());
  return true;
#else
  if (!request->hasHeader(name)) return false;
  *out = request->header(name).c_str();
  return true;
#endif
}
static std::string trim_ascii_(std::string s) {
  size_t b = 0;
  while (b < s.size() && (s[b] == ' ' || s[b] == '\t')) b++;
  size_t e = s.size();
  while (e > b && (s[e - 1] == ' ' || s[e - 1] == '\t')) e--;
  return s.substr(b, e - b);
}
static bool ascii_ieq_(const std::string &a, const std::string &b) {
  if (a.size() != b.size()) return false;
  for (size_t i = 0; i < a.size(); i++) {
    char ca = (a[i] >= 'A' && a[i] <= 'Z') ? (char) (a[i] + 32) : a[i];
    char cb = (b[i] >= 'A' && b[i] <= 'Z') ? (char) (b[i] + 32) : b[i];
    if (ca != cb) return false;
  }
  return true;
}
static std::string strip_default_http_port_(std::string host) {
  if (host.size() > 3 && host.compare(host.size() - 3, 3, ":80") == 0) {
    host.resize(host.size() - 3);
  }
  return host;
}
bool HeatWhisperPickerHandler::check_csrf_(AsyncWebServerRequest *request) const {
  std::string hdr;
  if (!req_header_value_(request, "X-HeatWhisper-Request", &hdr) || trim_ascii_(hdr) != "1") {
    return false;
  }
  std::string origin;
  if (req_header_value_(request, "Origin", &origin)) {
    origin = trim_ascii_(origin);
    if (!origin.empty()) {
      size_t scheme_end = origin.find("://");
      if (scheme_end == std::string::npos || scheme_end == 0) return false;
      std::string scheme = origin.substr(0, scheme_end);
      size_t auth_start = scheme_end + 3;
      size_t path_start = origin.find('/', auth_start);
      std::string authority = (path_start == std::string::npos)
                                  ? origin.substr(auth_start)
                                  : origin.substr(auth_start, path_start - auth_start);
      if (authority.empty()) return false;
      std::string host;
      if (!req_header_value_(request, "Host", &host)) return false;
      host = trim_ascii_(host);
      if (host.empty()) return false;
      if (ascii_ieq_(scheme, "http")) {
        authority = strip_default_http_port_(std::move(authority));
        host = strip_default_http_port_(std::move(host));
      }
      if (!ascii_ieq_(authority, host)) return false;
    }
  }
  std::string sfs;
  if (req_header_value_(request, "Sec-Fetch-Site", &sfs)) {
    sfs = trim_ascii_(sfs);
    if (!sfs.empty() && !ascii_ieq_(sfs, "same-origin") && !ascii_ieq_(sfs, "none")) {
      return false;
    }
  }
  return true;
}
void HeatWhisperPickerHandler::handleRequest(AsyncWebServerRequest *request) {
  if (request->method() == HTTP_POST) {
#ifdef USE_ESP32
    char url_buf[AsyncWebServerRequest::URL_BUF_SIZE];
    StringRef url = request->url_to(url_buf);
#else
    const auto &url = request->url();
#endif
    if (url == ESPHOME_F("/heatwhisper/ota/upload")) {
#ifdef HW_HAS_WEB_OTA
      this->handle_ota_upload_response_(request);
#else
      if (!this->check_csrf_(request)) {
        request->send(403, "text/plain", "forbidden: missing or invalid CSRF header");
        return;
      }
      request->send(404, "text/plain", "web firmware upload is unsupported on this board");
#endif
      return;
    }
    if (url == ESPHOME_F("/heatwhisper/control/enable")) {
      this->handle_control_enable_(request);
      return;
    }
    if (url == ESPHOME_F("/heatwhisper/control/disable")) {
      this->handle_control_disable_(request);
      return;
    }
    if (url == ESPHOME_F("/heatwhisper/reset_alarm")) {
      if (!this->check_csrf_(request)) {
        request->send(403, "text/plain", "forbidden: missing or invalid CSRF header");
        return;
      }
      if (!this->parent_->picker_unlocked()) {
        request->send(403, "text/plain", "picker locked: turn ON Unlock Register Picker in Home Assistant");
        return;
      }
      // Dispatches parent_->request_alarm_reset() on loopTask.
      auto cmd = std::make_shared<PickerCommand>();
      cmd->type = PickerCommand::RESET_ALARM;
      if (!this->parent_->dispatch_picker_command(cmd)) {
        request->send(503, "text/plain", "bridge busy");
        return;
      }
      request->send(cmd->http_status, "text/plain", cmd->http_body.c_str());
      return;
    }
    if (url == ESPHOME_F("/heatwhisper/registers/mode")) {
      this->handle_mode_save_(request);
      return;
    }
    this->handle_save_(request);
    return;
  }
  if (request->hasArg("format") && request->arg("format") == "json") {
    this->send_list_json_(request);
    return;
  }
  this->send_picker_html_(request);
}
void HeatWhisperPickerHandler::send_picker_html_(AsyncWebServerRequest *request) const {
  auto *resp = request->beginResponse(
      200, "text/html", reinterpret_cast<const uint8_t *>(HW_PICKER_HTML), sizeof(HW_PICKER_HTML) - 1);
  resp->addHeader("Cache-Control", "no-store");
  resp->addHeader("X-Content-Type-Options", "nosniff");
  request->send(resp);
}
static void picker_esc_(std::string &o, const char *s) {
  for (; *s; s++) {
    char c = *s;
    if (c == '"' || c == '\\') { o += '\\'; o += c; }
    else if (c == '\n') o += "\\n";
    else if (c == '\r') o += "\\r";
    else if (c == '\t') o += "\\t";
    else if ((unsigned char) c < 0x20) { char u[8]; snprintf(u, sizeof(u), "\\u%04X", c); o += u; }
    else o += c;
  }
}
static const char *hw_security_mode_text(SecurityMode m) {
  switch (m) {
    case SecurityMode::UNCLAIMED: return "unclaimed";
    case SecurityMode::CLAIMED: return "claimed";
    case SecurityMode::CONTROL: return "control";
  }
  return "unclaimed";
}
struct HeatWhisperPickerHandler::ListJsonCursor {
  explicit ListJsonCursor(const HeatWhisperComponent *parent);
  size_t read(char *out, size_t max_len);
 private:
  void produce_next_();
  const HeatWhisperComponent *parent_;
  PickerSnapshot snap_{};
  const HwModel *am_{nullptr};
  uint16_t n_{0};
  uint16_t idx_{0};
  bool have_model_{false};
  const char *model_{""};
  bool first_row_{true};
  struct SelEntry { uint16_t addr; bool ro; };
  SelEntry sel_sorted_[HW_MAX_SELECTION]{};
  uint16_t sel_n_{0};
  enum Stage : uint8_t { HEADER = 0, ROWS = 1, FOOTER = 2, DONE = 3 } stage_{HEADER};
  std::string pending_;
  size_t pending_off_{0};
};
std::string HeatWhisperPickerHandler::list_json_() const {
  ListJsonCursor cursor(this->parent_);
  std::string out;
  char buf[1024];
  for (;;) {
    size_t got = cursor.read(buf, sizeof(buf));
    if (got == 0) break;
    out.append(buf, got);
  }
  return out;
}
HeatWhisperPickerHandler::ListJsonCursor::ListJsonCursor(const HeatWhisperComponent *parent)
    : parent_(parent) {
  // Snapshotted from loopTask state (active_model(), is_modbus(), load_selection);
  // member meta_for keeps the picker and create_entities on the same metadata.
  parent_->snapshot_for_picker(&snap_);
  am_ = snap_.active_model;
  n_ = am_ != nullptr ? am_->meta_n : HW_FALLBACK_META_N;
  have_model_ = snap_.model_known;
  model_ = am_ != nullptr ? am_->name : "";  // frozen active model after a mismatch
  const uint16_t *cur = HW_DEFAULTS;  // effective set mirrors create_entities: saved, else defaults
  uint16_t cn = HW_DEFAULTS_N;
  bool has_saved = snap_.has_saved_sel;
  if (has_saved) { cur = snap_.saved_sel.addrs; cn = snap_.saved_sel.count; }
  bool force_ro = (snap_.security_mode != SecurityMode::CONTROL);
  uint16_t lim = std::min<uint16_t>(cn, HW_MAX_SELECTION);
  for (uint16_t c = 0; c < lim; c++) {
    sel_sorted_[sel_n_++] = {cur[c], !has_saved || force_ro || snap_.saved_sel.is_ro(c)};
  }
  std::sort(sel_sorted_, sel_sorted_ + sel_n_,
            [](const SelEntry &a, const SelEntry &b) { return a.addr < b.addr; });
  pending_.reserve(512);
}
size_t HeatWhisperPickerHandler::ListJsonCursor::read(char *out, size_t max_len) {
  size_t written = 0;
  while (written < max_len) {
    if (pending_off_ >= pending_.size()) {
      if (stage_ == DONE) break;
      pending_.clear();
      pending_off_ = 0;
      produce_next_();
      if (pending_.empty()) continue;
    }
    size_t avail = pending_.size() - pending_off_;
    size_t take = std::min(avail, max_len - written);
    memcpy(out + written, pending_.data() + pending_off_, take);
    pending_off_ += take;
    written += take;
  }
  return written;
}
void HeatWhisperPickerHandler::ListJsonCursor::produce_next_() {
  if (stage_ == HEADER) {
    pending_ += "{\"model\":";
    if (have_model_) {
      pending_ += '"';
      picker_esc_(pending_, model_);
      pending_ += '"';
    } else {
      pending_ += "null";  // waiting for pump announcement; page renders the notice
    }
    pending_ += ",\"addrs\":[";
    stage_ = ROWS;
    return;
  }
  if (stage_ == ROWS) {
    static const char *KINDS[] = {"sensor", "number", "switch", "select"};
    char num[48];
    while (idx_ < n_) {
      uint16_t addr = am_ != nullptr ? HW_META_POOL[am_->meta_idx[idx_]].addr : HW_FALLBACK_META[idx_].addr;
      idx_++;
      const HwMeta *meta = parent_->meta_for(addr);
      if (meta == nullptr) continue;
      const char *title = base_name_for(addr);  // HA-identical display names (Task 3 override table)
      if (title == nullptr) title = HW_STRINGS[meta->title_idx];
      if (title == nullptr) continue;
      int8_t hkind = meta->hint_kind;
      HwTier tier = safety::effective_tier(addr, meta->rw);
      bool uncl = safety::is_unclamped(addr, meta->rw, meta->min, meta->max, hkind);
      uint8_t kind = safety::resolve_kind(addr, meta->rw, hkind, false);
      if (addr < 20000 && kind != 0) kind = 0;  // 1xxxx range: queue_write drops writes, offer read-only
      auto it = std::lower_bound(sel_sorted_, sel_sorted_ + sel_n_, addr,
                                 [](const SelEntry &e, uint16_t a) { return e.addr < a; });
      bool en = (it != sel_sorted_ + sel_n_ && it->addr == addr);
      bool ro = (tier == HW_TIER_RO) || (en ? it->ro : uncl);
      if (!first_row_) pending_ += ',';
      first_row_ = false;
      snprintf(num, sizeof(num), "%u", addr);
      pending_ += "{\"a\":";
      pending_ += num;
      pending_ += ",\"t\":\"";
      picker_esc_(pending_, title);
      pending_ += "\",\"u\":\"";
      picker_esc_(pending_, HW_STRINGS[meta->unit_idx]);
      pending_ += "\",\"kind\":\"";
      pending_ += KINDS[kind > 3 ? 0 : kind];
      pending_ += "\",\"en\":";
      pending_ += en ? '1' : '0';
      pending_ += ",\"tier\":";
      pending_ += (char)('0' + (uint8_t) tier);
      if (ro) pending_ += ",\"ro\":1";
      if (uncl) pending_ += ",\"uncl\":1";
      if (meta->min != 0 || meta->max != 0) {
        snprintf(num, sizeof(num), ",\"min\":%ld,\"max\":%ld", (long) meta->min, (long) meta->max);
        pending_ += num;
      }
      if (meta->factor != 0 && meta->factor != 1) {
        snprintf(num, sizeof(num), ",\"f\":%d", (int) meta->factor);
        pending_ += num;
      }
      pending_ += '}';
      return;
    }
    stage_ = FOOTER;
  }
  if (stage_ == FOOTER) {
    // ponytail: everything above is byte-identical to the Nibe path; union suffix only.
    // Active proto is the configured mode; per-model proto from HW_TRANSPORTS membership
    // (Nibe maps double as MODBUS40 maps, same register numbers). In modbus mode the
    // addrs above already narrow to the configured model_ via the same lookup.
    pending_ += "],\"proto\":\"";
    pending_ += snap_.modbus ? "modbus" : "nibe";
    pending_ += "\",\"models\":[";
    bool first_model = true;
    for (uint8_t m = 0; m < HW_MODELS_N; m++) {
      if (!HW_MODELS[m].stable && !snap_.experimental_models) continue;
      bool modbus_capable = false;
      for (uint8_t t = 0; t < HW_TRANSPORTS_N; t++)
        if (HW_TRANSPORTS[t].model_idx == m) { modbus_capable = true; break; }
      if (!first_model) pending_ += ',';
      first_model = false;
      pending_ += "{\"m\":\"";
      picker_esc_(pending_, HW_MODELS[m].name);
      pending_ += "\",\"proto\":\"";
      pending_ += modbus_capable ? "modbus" : "nibe";
      pending_ += "\"}";
    }
    // Runtime Modbus override (no recompile): effective mode + model echo, plus
    // suggest_modbus while no NIBE announcement heard — the page emphasizes the
    // Modbus section then, collapses it once a model is known.
    pending_ += "],\"runtime\":{\"mode\":\"";
    pending_ += snap_.modbus ? "modbus" : "nibe";
    pending_ += "\",\"model\":\"";
    picker_esc_(pending_, model_);
    pending_ += "\"},\"reboot_required\":";
    pending_ += snap_.model_reboot_required ? '1' : '0';
    pending_ += ",\"suggest_modbus\":";
    pending_ += snap_.model_empty ? '1' : '0';
    // MODBUS40 poll status: whether the pump has polled 0x20 yet.
    pending_ += ",\"modbus40_seen\":";
    pending_ += snap_.modbus40_seen ? '1' : '0';
    pending_ += ",\"modbus_models\":[";
    bool mfirst = true;
    for (uint8_t t = 0; t < HW_TRANSPORTS_N; t++) {
      uint8_t mi = HW_TRANSPORTS[t].model_idx;
      if (mi >= HW_MODELS_N) continue;
      if (!HW_MODELS[mi].stable && !snap_.experimental_models) continue;
      if (!mfirst) pending_ += ',';
      mfirst = false;
      pending_ += '"';
      picker_esc_(pending_, HW_MODELS[mi].name);
      pending_ += '"';
    }
    pending_ += "],\"experimental_models\":";
    pending_ += snap_.experimental_models ? '1' : '0';
    pending_ += ",\"security_mode\":\"";
    pending_ += hw_security_mode_text(snap_.security_mode);
    pending_ += "\",\"picker_unlocked\":";
    pending_ += snap_.picker_unlocked ? '1' : '0';
    pending_ += ",\"control_pending_reboot\":";
    pending_ += snap_.control_pending_reboot ? '1' : '0';
    pending_ += ",\"fw_version\":\"";
    picker_esc_(pending_, HW_FW_VERSION);
    pending_ += "\",\"bus_healthy\":";
    pending_ += snap_.bus_healthy ? '1' : '0';
    pending_ += ",\"write_status\":\"";
    picker_esc_(pending_, HeatWhisperComponent::write_status_to_text_(snap_.write_status));
    pending_ += "\",\"ota_upload_supported\":";
    pending_ += snap_.ota_upload_supported ? '1' : '0';
    pending_ += ",\"ota_upload_unlocked\":";
    pending_ += snap_.ota_upload_unlocked ? '1' : '0';
    pending_ += '}';
    stage_ = DONE;
  }
}
void HeatWhisperPickerHandler::send_list_json_(AsyncWebServerRequest *request) const {
#ifdef USE_ESP32
  httpd_resp_set_status(*request, HTTPD_200);
  httpd_resp_set_type(*request, "application/json");
  httpd_resp_set_hdr(*request, "Cache-Control", "no-store");
  httpd_resp_set_hdr(*request, "X-Content-Type-Options", "nosniff");
  auto cursor = std::make_unique<ListJsonCursor>(this->parent_);
  static constexpr size_t kChunkSize = 1536;
  std::unique_ptr<char[]> chunk(new char[kChunkSize]);
  for (;;) {
    size_t got = cursor->read(chunk.get(), kChunkSize);
    if (got == 0) break;
    if (httpd_resp_send_chunk(*request, chunk.get(), (ssize_t) got) != ESP_OK) return;
  }
  httpd_resp_send_chunk(*request, nullptr, 0);
#else
  auto cursor = std::make_shared<ListJsonCursor>(this->parent_);
  auto *resp = request->beginChunkedResponse(
      "application/json",
      [cursor](uint8_t *buffer, size_t max_len, size_t /*index*/) -> size_t {
        return cursor->read(reinterpret_cast<char *>(buffer), max_len);
      });
  resp->addHeader("Cache-Control", "no-store");
  resp->addHeader("X-Content-Type-Options", "nosniff");
  request->send(resp);
#endif
}
void HeatWhisperPickerHandler::handle_control_enable_(AsyncWebServerRequest *request) {
  if (!this->check_csrf_(request)) {
    request->send(403, "text/plain", "forbidden: missing or invalid CSRF header");
    return;
  }
  if (!this->parent_->api_provisioned()) {
    request->send(403, "text/plain", "unclaimed device: add HeatWhisper in Home Assistant first");
    return;
  }
  if (!this->parent_->picker_unlocked()) {
    request->send(403, "text/plain", "picker locked: turn ON Unlock Register Picker in Home Assistant");
    return;
  }
  if (!this->parent_->model_known()) {
    request->send(409, "text/plain", "unknown model: control enable locked");
    return;
  }
  std::string model = request->hasArg("model") ? request->arg("model").c_str() : std::string();
  std::string protocol = request->hasArg("protocol") ? request->arg("protocol").c_str() : std::string();
  std::string firmware = request->hasArg("firmware") ? request->arg("firmware").c_str() : std::string();
  uint8_t selected_protocol = protocol == "0" ? 0 : protocol == "1" ? 1 : 2;
  uint8_t active_protocol = this->parent_->is_modbus() ? 1 : 0;
  if (model.empty() || firmware.empty() || selected_protocol > 1 || selected_protocol != active_protocol) {
    request->send(400, "text/plain",
                  "model, protocol=0|1 matching active transport, and exact firmware confirmation required");
    return;
  }
  auto cmd = std::make_shared<PickerCommand>();
  cmd->type = PickerCommand::ENABLE_CONTROL;
  cmd->model = std::move(model);
  cmd->protocol = selected_protocol;
  cmd->firmware = std::move(firmware);
  if (!this->parent_->dispatch_picker_command(cmd)) {
    request->send(503, "text/plain", "bridge busy");
    return;
  }
  request->send(cmd->http_status, "text/plain", cmd->http_body.c_str());
}
void HeatWhisperPickerHandler::handle_control_disable_(AsyncWebServerRequest *request) {
  if (!this->check_csrf_(request)) {
    request->send(403, "text/plain", "forbidden: missing or invalid CSRF header");
    return;
  }
  if (!this->parent_->api_provisioned()) {
    request->send(403, "text/plain", "unclaimed device: add HeatWhisper in Home Assistant first");
    return;
  }
  if (!this->parent_->picker_unlocked()) {
    request->send(403, "text/plain", "picker locked: turn ON Unlock Register Picker in Home Assistant");
    return;
  }
  auto cmd = std::make_shared<PickerCommand>();
  cmd->type = PickerCommand::DISABLE_CONTROL;
  if (!this->parent_->dispatch_picker_command(cmd)) {
    request->send(503, "text/plain", "bridge busy");
    return;
  }
  request->send(cmd->http_status, "text/plain", cmd->http_body.c_str());
}
void HeatWhisperPickerHandler::handle_save_(AsyncWebServerRequest *request) {
  if (!this->check_csrf_(request)) {
    request->send(403, "text/plain", "forbidden: missing or invalid CSRF header");
    return;
  }
  if (!this->parent_->api_provisioned()) {
    request->send(403, "text/plain", "unclaimed device: add HeatWhisper in Home Assistant first");
    return;
  }
  if (!this->parent_->picker_unlocked()) {
    request->send(403, "text/plain", "picker locked: turn ON Unlock Register Picker in Home Assistant");
    return;
  }
  if (this->parent_->model_reboot_required()) {
    request->send(409, "text/plain", "model changed: reboot required before saving selection");
    return;
  }
  if (!this->parent_->model_known()) {
    request->send(409, "text/plain", "unknown model: selection locked; set protocol and model in YAML and flash");
    return;
  }
  std::string s = request->hasArg("addrs") ? request->arg("addrs").c_str() : std::string();
  auto cmd = std::make_shared<PickerCommand>();
  cmd->type = PickerCommand::SAVE_SELECTION;
  std::string bad;
  // parse_selection_csv handles dupe elimination before checking the HW_MAX_SELECTION cap.
  auto err = safety::parse_selection_csv(
      s, [this](uint16_t a) { return this->parent_->meta_for(a) != nullptr; },
      cmd->addrs, &cmd->ro_mask, &cmd->count, HW_MAX_SELECTION, &bad);
  if (err == safety::SelectionParseError::BAD_TOKEN) {
    std::string msg = "bad addr '" + bad + "'";
    request->send(400, "text/plain", msg.c_str());
    return;
  }
  if (err == safety::SelectionParseError::UNKNOWN_ADDR) {
    std::string msg = "unknown register " + bad;
    request->send(400, "text/plain", msg.c_str());
    return;
  }
  if (err == safety::SelectionParseError::TOO_MANY) {
    char m[32];
    snprintf(m, sizeof(m), "too many (max %u)", HW_MAX_SELECTION);
    request->send(400, "text/plain", m);
    return;
  }
  if (!this->parent_->dispatch_picker_command(cmd)) {
    request->send(503, "text/plain", "bridge busy");
    return;
  }
  request->send(cmd->http_status, "text/plain", cmd->http_body.c_str());
}
void HeatWhisperPickerHandler::handle_mode_save_(AsyncWebServerRequest *request) {
  if (!this->check_csrf_(request)) {
    request->send(403, "text/plain", "forbidden: missing or invalid CSRF header");
    return;
  }
  if (!this->parent_->api_provisioned()) {
    request->send(403, "text/plain", "unclaimed device: add HeatWhisper in Home Assistant first");
    return;
  }
  if (!this->parent_->picker_unlocked()) {
    request->send(403, "text/plain", "picker locked: turn ON Unlock Register Picker in Home Assistant");
    return;
  }
  if (!this->parent_->model_known()) {
    request->send(409, "text/plain", "unknown model: mode change locked; set protocol and model in YAML and flash");
    return;
  }
  auto cmd = std::make_shared<PickerCommand>();
  cmd->type = PickerCommand::SAVE_MODE;
  cmd->mode = request->hasArg("mode") ? request->arg("mode").c_str() : std::string();
  cmd->model = request->hasArg("model") ? request->arg("model").c_str() : std::string();
  if (!this->parent_->dispatch_picker_command(cmd)) {
    request->send(503, "text/plain", "bridge busy");
    return;
  }
  request->send(cmd->http_status, "text/plain", cmd->http_body.c_str());
}
void HeatWhisperPickerHandler::handleBody(AsyncWebServerRequest *request, uint8_t *data, size_t len, size_t index,
                                          size_t total) {
#ifdef HW_HAS_WEB_OTA
#ifdef USE_ESP32
  char url_buf[AsyncWebServerRequest::URL_BUF_SIZE];
  StringRef url = request->url_to(url_buf);
#else
  const auto &url = request->url();
#endif
  if (request->method() != HTTP_POST || url != ESPHOME_F("/heatwhisper/ota/upload")) return;
  std::lock_guard<std::mutex> lock(this->ota_mu_);
  if (index == 0) {
    if (this->ota_request_ != nullptr && this->ota_request_ != request) {
      return;
    }
    if (!this->check_csrf_(request)) {
      return;
    }
    this->ota_request_ = request;
    this->ota_written_ = 0;
    this->ota_total_ = total;
    this->ota_last_chunk_ms_ = millis();
    this->ota_status_code_ = 0;
    this->ota_done_ = false;
    this->ota_error_.clear();
    if (!this->parent_->ota_upload_supported()) {
      this->ota_status_code_ = 404;
      this->ota_error_ = "web firmware upload is disabled in this profile";
      return;
    }
    if (!this->parent_->api_provisioned()) {
      this->ota_status_code_ = 403;
      this->ota_error_ = "unclaimed device: add HeatWhisper in Home Assistant first";
      return;
    }
    if (!this->parent_->ota_upload_unlocked()) {
      this->ota_status_code_ = 403;
      this->ota_error_ = "firmware upload locked: turn ON Unlock Firmware Upload in Home Assistant";
      return;
    }
    if (total == 0) {
      this->ota_status_code_ = 400;
      this->ota_error_ = "empty firmware image";
      return;
    }
    this->ota_backend_ = ota::make_ota_backend();
    auto res = this->ota_backend_ ? this->ota_backend_->begin(total) : ota::OTA_RESPONSE_ERROR_MAGIC;
    if (res != ota::OTA_RESPONSE_OK) {
      if (this->ota_backend_) {
        this->ota_backend_->abort();
        this->ota_backend_.reset();
      }
      char err_buf[48];
      snprintf(err_buf, sizeof(err_buf), "OTA begin failed (0x%02X)", (unsigned) res);
      this->ota_status_code_ = 400;
      this->ota_error_ = err_buf;
      this->parent_->request_ota_relock();
      return;
    }
  }
  if (request != this->ota_request_) return;
  if (this->ota_status_code_ != 0 && !this->ota_error_.empty()) return;
  if (!this->parent_->ota_upload_unlocked()) {
    if (this->ota_backend_) {
      this->ota_backend_->abort();
      this->ota_backend_.reset();
    }
    this->ota_status_code_ = 403;
    this->ota_error_ = "firmware upload aborted: upload switch locked";
    return;
  }
  if (!this->ota_backend_) {
    this->ota_status_code_ = 400;
    this->ota_error_ = "missing OTA session (start at offset 0)";
    return;
  }
  if (index != this->ota_written_ || len == 0 || data == nullptr || index + len > this->ota_total_) {
    this->ota_backend_->abort();
    this->ota_backend_.reset();
    this->ota_status_code_ = 400;
    this->ota_error_ = "invalid firmware stream offset/size";
    this->parent_->request_ota_relock();
    return;
  }
  auto wres = this->ota_backend_->write(data, len);
  if (wres != ota::OTA_RESPONSE_OK) {
    this->ota_backend_->abort();
    this->ota_backend_.reset();
    char err_buf[48];
    snprintf(err_buf, sizeof(err_buf), "OTA write failed (0x%02X)", (unsigned) wres);
    this->ota_status_code_ = 400;
    this->ota_error_ = err_buf;
    this->parent_->request_ota_relock();
    return;
  }
  this->ota_written_ += len;
  this->ota_last_chunk_ms_ = millis();
  if (this->ota_written_ == this->ota_total_) {
    auto eres = this->ota_backend_->end();
    this->ota_backend_.reset();
    if (eres != ota::OTA_RESPONSE_OK) {
      char err_buf[48];
      snprintf(err_buf, sizeof(err_buf), "OTA end failed (0x%02X)", (unsigned) eres);
      this->ota_status_code_ = 400;
      this->ota_error_ = err_buf;
      this->parent_->request_ota_relock();
      return;
    }
    this->ota_status_code_ = 200;
    this->ota_done_ = true;
    this->parent_->request_ota_relock();
    this->parent_->schedule_ota_reboot();
  }
#else
  (void) request; (void) data; (void) len; (void) index; (void) total;
#endif
}
#ifdef HW_HAS_WEB_OTA
void HeatWhisperPickerHandler::handle_ota_upload_response_(AsyncWebServerRequest *request) {
  std::lock_guard<std::mutex> lock(this->ota_mu_);
  if (!this->check_csrf_(request)) {
    if (this->ota_request_ == request) {
      if (this->ota_backend_) {
        this->ota_backend_->abort();
        this->ota_backend_.reset();
      }
      this->ota_request_ = nullptr;
      this->ota_written_ = 0;
      this->ota_total_ = 0;
      this->ota_status_code_ = 0;
      this->ota_done_ = false;
      this->ota_error_.clear();
    }
    request->send(403, "text/plain", "forbidden: missing or invalid CSRF header");
    return;
  }
  if (this->ota_request_ != nullptr && this->ota_request_ != request) {
    request->send(409, "text/plain", "firmware upload already in progress");
    return;
  }
  if (!this->parent_->ota_upload_supported()) {
    if (this->ota_request_ == request) {
      this->ota_request_ = nullptr;
      this->ota_status_code_ = 0;
      this->ota_error_.clear();
    }
    request->send(404, "text/plain", "web firmware upload is disabled in this profile");
    return;
  }
  if (this->ota_request_ == nullptr) {
    if (!this->parent_->api_provisioned()) {
      request->send(403, "text/plain", "unclaimed device: add HeatWhisper in Home Assistant first");
      return;
    }
    if (!this->parent_->ota_upload_unlocked()) {
      request->send(403, "text/plain", "firmware upload locked: turn ON Unlock Firmware Upload in Home Assistant");
      return;
    }
    request->send(400, "text/plain", "empty firmware image");
    return;
  }
  int code = this->ota_status_code_;
  std::string msg = this->ota_error_;
  bool done = this->ota_done_;
  if (this->ota_backend_) {
    this->ota_backend_->abort();
    this->ota_backend_.reset();
    if (code == 0) {
      code = 400;
      msg = "incomplete firmware upload";
    }
    this->parent_->request_ota_relock();
  }
  this->ota_request_ = nullptr;
  this->ota_written_ = 0;
  this->ota_total_ = 0;
  this->ota_status_code_ = 0;
  this->ota_done_ = false;
  this->ota_error_.clear();
  if (done && code == 200) {
    request->send(200, "text/plain", "firmware upload complete; rebooting");
    return;
  }
  request->send(code != 0 ? code : 400, "text/plain",
                msg.empty() ? "firmware upload failed" : msg.c_str());
}
#endif
void HeatWhisperPickerHandler::loop() {
#ifdef HW_HAS_WEB_OTA
  std::lock_guard<std::mutex> lock(this->ota_mu_);
  if (!this->ota_backend_) return;
  uint32_t now = millis();
  if (!this->parent_->ota_upload_unlocked()) {
    ESP_LOGW("heatwhisper", "Aborting firmware upload: unlock switch turned OFF");
    this->ota_backend_->abort();
    this->ota_backend_.reset();
    this->ota_status_code_ = 403;
    this->ota_error_ = "firmware upload aborted: upload switch locked";
    return;
  }
  if ((now - this->ota_last_chunk_ms_) >= kOtaUploadStallTimeoutMs) {
    ESP_LOGW("heatwhisper", "Aborting stalled firmware upload after %ums", (unsigned) kOtaUploadStallTimeoutMs);
    this->ota_backend_->abort();
    this->ota_backend_.reset();
    this->ota_request_ = nullptr;
    this->ota_written_ = 0;
    this->ota_total_ = 0;
    this->ota_status_code_ = 0;
    this->ota_done_ = false;
    this->ota_error_.clear();
    this->parent_->request_ota_relock();
  }
#endif
}
#endif  // USE_NETWORK && !USE_ZEPHYR
}  // namespace heatwhisper
}  // namespace esphome
