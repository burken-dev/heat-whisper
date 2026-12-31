// components/heatwhisper/heatwhisper.cpp (lifecycle + grants + runtime entities)
#include "heatwhisper.h"
#include "esphome/components/sensor/filter.h"
#include "esphome/core/hal.h"
#include "esphome/core/helpers.h"
#ifdef USE_API_NOISE
#include "esphome/components/api/api_server.h"
#endif
#include <algorithm>
#include <cmath>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <limits>
namespace esphome {
namespace heatwhisper {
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
  return prune_safeguards_for_selection_();
}
void HeatWhisperComponent::refresh_saved_selection_() {
  HeatWhisperSelection sel{};
  bool has = load_selection(&sel);
  HW_STATE_LOCK();
  has_saved_sel_ = has;
  if (has) saved_sel_ = sel;
  else saved_sel_ = HeatWhisperSelection{};
}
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

const char *HeatWhisperComponent::security_mode_to_text_(SecurityMode m) {
  switch (m) {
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

void HeatWhisperComponent::drain_writes_failed_locked_() {
  while (!writes_.empty()) {
    WriteRequest dropped = writes_.front();
    writes_.pop_failed();
    if (dropped.source == WriteSource::SAFEGUARD_RESTORE) {
      for (auto &rt : safeguards_) {
        if (rt.addr != dropped.addr || rt.restore != RestorePhase::QUEUED) continue;
        rt.restore = RestorePhase::IDLE;
        rt.restore_delayed = true;
        rt.restore_retry_since_ms = millis();
        break;
      }
      continue;
    }
    write_status_.begin(dropped.addr, dropped.raw, dropped.dedupe);
    write_status_.failed();
  }
}

void HeatWhisperComponent::revoke_control_grant() {
  invalidate_control_grant();
  {
    HW_STATE_LOCK();
    drain_writes_failed_locked_();
  }
  publish_write_diagnostics_();
  publish_safeguard_diagnostics_();
}

void HeatWhisperComponent::factory_reset_pairing() {
  ESP_LOGW("heatwhisper",
           "Physical BOOT button held 10s: revoking control grant, clearing API Noise PSK, and rebooting into 15-min pairing window");
  revoke_control_grant();
#if defined(USE_API_NOISE) && !defined(USE_API_NOISE_PSK_FROM_YAML)
  if (esphome::api::global_api_server != nullptr) {
    esphome::api::global_api_server->clear_noise_psk(false);
  }
#endif
  if (api_provisioned_override_ >= 0) api_provisioned_override_ = 0;
  sync_preferences_();
  App.safe_reboot();
}

SecurityMode HeatWhisperComponent::compute_security_mode_no_nvs_locked_(
    bool provisioned, bool *out_invalidate) const {
  auto fail = [out_invalidate](SecurityMode mode, bool inv) {
    if (out_invalidate != nullptr) *out_invalidate = inv;
    return mode;
  };
  if (!provisioned) return fail(SecurityMode::UNCLAIMED, grant_present_);
  if (!grant_present_) return fail(SecurityMode::CLAIMED, false);
  if (!grant_valid(&grant_)) return fail(SecurityMode::CLAIMED, true);
  bool protocol_matches = grant_.protocol == 0u;
  if (!protocol_matches) return fail(SecurityMode::CLAIMED, true);
  if (active_model_ == nullptr) {
    // Autodetect may not have announced yet after OTA; stay read-only without destroying the grant.
    return fail(SecurityMode::CLAIMED, false);
  }
  bool model_matches = strcmp(active_model_->name, grant_.confirmed_model) == 0;
  if (!model_matches) return fail(SecurityMode::CLAIMED, true);
  return fail(effective_mode(true, &grant_, model_matches, protocol_matches), false);
}

SecurityMode HeatWhisperComponent::security_mode() const {
  bool provisioned = api_provisioned();
  bool should_invalidate = false;
  SecurityMode result = SecurityMode::CLAIMED;
  {
    HW_STATE_LOCK();
    result = compute_security_mode_no_nvs_locked_(provisioned, &should_invalidate);
  }
  if (should_invalidate) invalidate_control_grant();
  return result;
}

bool HeatWhisperComponent::enable_control(const std::string &model, uint8_t protocol,
                                          const std::string &firmware_confirmation,
                                          const std::string &preset) {
  if (!api_provisioned()) return false;
  if (firmware_confirmation != HW_FW_VERSION) return false;
  if (!preset.empty() && preset != "optimizer") return false;
  bool reboot_req = false, known = false;
  const HwModel *am = nullptr;
  {
    HW_STATE_LOCK();
    reboot_req = model_reboot_required_;
    known = model_known_;
    am = active_model_;
  }
  if (reboot_req) return false;
  if (!known || am == nullptr || model != am->name) return false;
  if (model.size() >= sizeof(grant_.confirmed_model)) return false;
  if (protocol != 0u) return false;

  HeatWhisperSelection opt_sel{};
  bool apply_optimizer = (preset == "optimizer");
  if (apply_optimizer) {
    static constexpr uint16_t kOptimizerWritable[] = {47011, 47041, 47370, 47371, 47387, 48132};
    opt_sel.version = 2;
    uint64_t ro_mask = 0;
    uint16_t lim = std::min(HW_DEFAULTS_N, HW_MAX_SELECTION);
    for (uint16_t i = 0; i < lim; i++) {
      uint16_t addr = HW_DEFAULTS[i];
      const HwMeta *meta = meta_for_model_(am, addr);
      if (meta == nullptr) continue;
      bool opt_rw = false;
      for (uint16_t w : kOptimizerWritable) {
        if (addr == w) { opt_rw = true; break; }
      }
      if (!opt_rw || safety::effective_tier(addr, meta->rw) == HW_TIER_RO) {
        if (safety::effective_tier(addr, meta->rw) != HW_TIER_RO) {
          ro_mask |= (uint64_t{1} << opt_sel.count);
        }
      }
      opt_sel.addrs[opt_sel.count++] = addr;
    }
    opt_sel.set_ro_mask(ro_mask);
    ESPPreferenceObject sel_pref = global_preferences->make_preference<HeatWhisperSelection>(HW_SEL_V2_TYPE, true);
    if (!sel_pref.save(&opt_sel)) return false;
  }

  ControlGrant next{};
  next.version = kControlGrantVersion;
  next.protocol = 0;
  strncpy(next.confirmed_model, model.c_str(), sizeof(next.confirmed_model) - 1);
  next.pending_reboot = 1;  // writes stay blocked until the next boot clears this flag
  ESPPreferenceObject pref = global_preferences->make_preference<ControlGrant>(HW_GRANT_TYPE, true);
  if (!pref.save(&next)) return false;
  sync_preferences_();
  {
    HW_STATE_LOCK();
    grant_ = next;
    grant_present_ = true;
    if (apply_optimizer) {
      saved_sel_ = opt_sel;
      has_saved_sel_ = true;
    }
    drain_writes_failed_locked_();
  }
  if (apply_optimizer) {
    if (!prune_safeguards_for_selection_()) {
      ESP_LOGW("heatwhisper", "Optimizer preset safeguard prune failed to persist");
    }
  }
  publish_write_diagnostics_();
  publish_safeguard_diagnostics_();
  return true;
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

bool HeatWhisperComponent::request_alarm_reset(QueueResult *result) {
  auto finish = [&](QueueResult r) {
    if (result != nullptr) *result = r;
    return r == QueueResult::ENQUEUED || r == QueueResult::EVICTED_OLDEST;
  };
  if (security_mode() != SecurityMode::CONTROL || !register_write_allowed(45171)) {
    return finish(QueueResult::DROPPED_UNAUTHORIZED);
  }
  return finish(queue_write(45171, 1, false));
}

// apply_runtime_mode_: flash override wins over codegen; runs before entities
// so list_json_/create_entities see the effective model. Legacy non-NIBE NVS
// records fall back to native NIBE autodetect.
void HeatWhisperComponent::apply_runtime_mode_() {
  HeatWhisperMode m{};
  if (!load_mode(&m)) return;
  if (m.mode == 0) {
    HW_STATE_LOCK();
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
  ESP_LOGW("heatwhisper", "Ignoring legacy non-NIBE mode=%u in NVS; falling back to native NIBE autodetect",
           (unsigned) m.mode);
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
const char *base_name_for(uint16_t addr) {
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
  auto reserve_safeguard_title = [&](const std::string &base, uint16_t addr) {
    std::string candidate = base;
    uint32_t hash = 0;
    unsigned attempt = 0;
    for (;;) {
      hash = fnv1_hash_object_id(candidate.c_str(), candidate.size());
      bool duplicate = false;
      for (uint32_t used : used_hashes) {
        if (used == hash) duplicate = true;
      }
      if (!duplicate) break;
      attempt++;
      candidate = base + " (" + std::to_string(addr) +
                  (attempt == 1 ? "" : "-" + std::to_string(attempt)) + ")";
    }
    safeguard_entity_names_.push_back(candidate);
    used_hashes.push_back(hash);
    return hash;
  };
  for (const auto &rt : safeguards_) {
    const HwMeta *meta = meta_for(rt.addr);
    if (meta == nullptr) continue;
    const char *base = base_name_for(rt.addr);
    if (base == nullptr) base = HW_STRINGS[meta->title_idx];
    if (base == nullptr) continue;

    uint32_t status_hash = reserve_safeguard_title(std::string(base) + " Safeguard", rt.addr);
    const std::string &status_title = safeguard_entity_names_.back();
    auto *status = new esphome::text_sensor::TextSensor();
    App.register_text_sensor(status, status_title.c_str(), status_hash,
                             (uint32_t) ENTITY_CATEGORY_DIAGNOSTIC << ENTITY_FIELD_ENTITY_CATEGORY_SHIFT);
    safeguard_status_sensors_.push_back({rt.addr, status});

    uint32_t reset_hash = reserve_safeguard_title(std::string("Reset ") + base + " Safeguard", rt.addr);
    const std::string &reset_title = safeguard_entity_names_.back();
    auto *reset = new HeatWhisperSafeguardResetButton();
    reset->set_parent(this);
    reset->set_register(rt.addr);
    App.register_button(reset, reset_title.c_str(), reset_hash,
                        (uint32_t) ENTITY_CATEGORY_CONFIG << ENTITY_FIELD_ENTITY_CATEGORY_SHIFT);
  }
  publish_safeguard_diagnostics_();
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
  if (control_enabled()) {
    auto *reset = new HeatWhisperAlarmResetButton();
    reset->set_parent(this);
    const char *title = "Reset Heat Pump Alarm";
    App.register_button(reset, title, fnv1_hash_object_id(title, strlen(title)),
                        (uint32_t) ENTITY_CATEGORY_CONFIG << ENTITY_FIELD_ENTITY_CATEGORY_SHIFT);
  }
}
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
  refresh_saved_selection_();  // resolve saved selection before safeguard gating
  load_safeguards_();
  fallback_entities_ = !model_known_;
  create_entities();  // unpinned setup immediately exposes conservative fallback sensors
  ensure_polled(45001);  // always poll alarm register for OTA alarm-251 recovery
#ifdef USE_OTA_STATE_LISTENER
  esphome::ota::get_global_ota_callback()->add_global_state_listener(this);
#endif
  publish_write_diagnostics_(true);
}
void HeatWhisperComponent::loop() {
  capture_loop_thread_();
  process_pending_picker_command_();
  uint32_t loop_now = millis();
  tick_safeguards_(loop_now);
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
  if (tick_ota_upload_(loop_now)) return;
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
  process_nibe_rx_();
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
void HeatWhisperAlarmResetButton::press_action() {
  if (parent_ != nullptr) parent_->request_alarm_reset();
}
void HeatWhisperSafeguardResetButton::press_action() {
  if (parent_ != nullptr) (void) parent_->safeguard_recovery_action(addr_);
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
}  // namespace heatwhisper
}  // namespace esphome
