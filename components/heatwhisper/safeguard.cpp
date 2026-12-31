// components/heatwhisper/safeguard.cpp — safeguard persistence, strict
// fallback validation, and the external-write latch gate. Runtime restoration
// (readback observation, restore scheduling, recovery) is Task 4.
#include "heatwhisper.h"
#include <cstdlib>
#include <cstring>

namespace esphome {
namespace heatwhisper {

namespace {
// Entry cap tied to the persisted layout and the selection-slot cap so they
// cannot drift apart.
constexpr uint16_t kMaxSafeguardEntries =
    sizeof(HeatWhisperSafeguards{}.entries) / sizeof(HeatWhisperSafeguards{}.entries[0]);
static_assert(kMaxSafeguardEntries == 50, "safeguard record entry cap");
static_assert(kMaxSafeguardEntries == kMaxSelectionSlots, "safeguard entries match selection slots");

// Select options are encoded as "raw:label;raw:label". Match only an exact
// non-negative decimal token (no leading whitespace or sign) before each ':'
// against the requested raw fallback. Generated options are plain digits.
bool select_declares_raw_(const char *opts, int32_t raw) {
  if (opts == nullptr || raw < 0) return false;
  for (const char *p = opts; *p;) {
    const char *colon = std::strchr(p, ':');
    if (colon == nullptr) break;
    if (colon > p) {
      bool ok = true;
      long v = 0;
      for (const char *q = p; q < colon; q++) {
        if (*q < '0' || *q > '9') {
          ok = false;
          break;
        }
        v = v * 10 + (*q - '0');
      }
      if (ok && v == static_cast<long>(raw)) return true;
    }
    p = colon + 1;
    while (*p && *p != ';') p++;
    if (*p == ';') p++;
  }
  return false;
}

bool valid_timeout_sec_(uint32_t sec) {
  return sec >= static_cast<uint32_t>(kMinSafeguardTimeoutMinutes) * 60 &&
         sec <= static_cast<uint32_t>(kMaxSafeguardTimeoutMinutes) * 60;
}

// Structural validation of a persisted record: version, capacity, a properly
// terminated model string, and no duplicate/latch-flag anomalies. Metadata and
// fallback validity are (re)checked against the active model at load time.
bool valid_stored_safeguards_(const HeatWhisperSafeguards &s) {
  if (s.version != 1) return false;
  if (s.count > kMaxSafeguardEntries) return false;
  if (s.model[0] == '\0' || s.model[sizeof(s.model) - 1] != '\0') return false;
  for (uint16_t i = 0; i < s.count; i++) {
    if (s.entries[i].latched > 1) return false;
    for (uint16_t j = i + 1; j < s.count; j++) {
      if (s.entries[i].addr == s.entries[j].addr) return false;
    }
  }
  return true;
}
}  // namespace

bool HeatWhisperComponent::safeguard_fallback_allowed(uint16_t addr, int32_t raw) const {
  if (!nibe::is_writable(addr)) return false;
  const HwMeta *meta = meta_for(addr);
  if (meta == nullptr) return false;
  if (safety::effective_tier(addr, meta->rw) == HW_TIER_RO) return false;
  uint8_t kind = safety::resolve_kind(addr, meta->rw, meta->hint_kind, false);
  if (addr < 20000 && kind != 0) return false;  // 1xxxx range drops writes: read-only
  switch (kind) {
    case 2:  // switch: only 0/1
      return raw == 0 || raw == 1;
    case 3:  // select: only declared raw options
      return select_declares_raw_(HW_STRINGS[meta->opts_idx], raw);
    case 1:  // bounded number: catalog min/max; unclamped numbers are ineligible
      if (meta->min == 0 && meta->max == 0) return false;
      return raw >= meta->min && raw <= meta->max;
    default:
      return false;
  }
}

bool HeatWhisperComponent::safeguard_external_write_allowed(uint16_t addr) const {
  HW_STATE_LOCK();
  for (uint16_t b : safeguard_blocked_) {
    if (b == addr) return false;  // latched config is now invalid: fail closed
  }
  for (const auto &e : safeguards_) {
    if (e.addr == addr) return e.timer.external_write_allowed();
  }
  return true;
}

// Persist a candidate with every same-model live latch overlaid. A clear may
// exclude only its target; deliberate config removal may exclude omitted entries.
// A successful unrelated save must not erase or hide another unpersisted latch.
bool HeatWhisperComponent::commit_safeguards_(const HeatWhisperSafeguards &candidate,
                                              uint16_t clear_addr, bool allow_removal) {
  HeatWhisperSafeguards attempted = candidate;
  std::string runtime_model;
  {
    HW_STATE_LOCK();
    runtime_model = saved_safeguards_.model;
    if (attempted.version == 1 && runtime_model == attempted.model) {
      for (uint16_t i = 0; i < attempted.count; i++) {
        if (attempted.entries[i].addr == clear_addr) continue;
        for (const auto &rt : safeguards_) {
          if (rt.addr == attempted.entries[i].addr && rt.timer.latched()) {
            attempted.entries[i].latched = 1;
            break;
          }
        }
      }
    }
  }
  ESPPreferenceObject pref =
      global_preferences->make_preference<HeatWhisperSafeguards>(HW_SAFEGUARD_TYPE, true);
  bool ok = pref.save(&attempted);
  if (ok) sync_preferences_();
  {
    HW_STATE_LOCK();
    if (ok) saved_safeguards_ = attempted;
    bool failed = !ok;
    if (ok && attempted.version == 1 && runtime_model == attempted.model) {
      for (const auto &rt : safeguards_) {
        if (!rt.timer.latched() || rt.addr == clear_addr) continue;
        bool found = false;
        bool persisted = false;
        for (uint16_t i = 0; i < attempted.count; i++) {
          if (attempted.entries[i].addr != rt.addr) continue;
          found = true;
          persisted = attempted.entries[i].latched != 0;
          break;
        }
        if ((found && !persisted) || (!found && !allow_removal)) {
          failed = true;
          break;
        }
      }
    }
    safeguard_persist_failed_ = failed;
  }
  return ok;
}

// Re-persist the current saved config (Task 4 live-latch extension point).
bool HeatWhisperComponent::persist_safeguards_() {
  HW_SAFEGUARD_SAVE_LOCK();
  HeatWhisperSafeguards current{};
  {
    HW_STATE_LOCK();
    current = saved_safeguards_;
  }
  return commit_safeguards_(current, 0, true);
}

bool HeatWhisperComponent::persist_safeguard_latch_(uint16_t addr, bool latched) {
  HW_SAFEGUARD_SAVE_LOCK();
  return persist_safeguard_latch_locked_(addr, latched);
}

bool HeatWhisperComponent::persist_safeguard_latch_locked_(uint16_t addr, bool latched) {
  HeatWhisperSafeguards next{};
  {
    HW_STATE_LOCK();
    next = saved_safeguards_;
  }
  for (uint16_t i = 0; i < next.count; i++) {
    if (next.entries[i].addr != addr) continue;
    next.entries[i].latched = latched ? 1 : 0;
    return commit_safeguards_(next, latched ? 0 : addr, false);
  }
  {
    HW_STATE_LOCK();
    safeguard_persist_failed_ = true;
  }
  return false;
}

bool HeatWhisperComponent::save_safeguards(const SafeguardConfig *entries, uint16_t count) {
  HW_SAFEGUARD_SAVE_LOCK();
  if (count > kMaxSafeguardEntries) return false;

  // count 0 clears the record; permitted with entries == nullptr and even
  // without a known active model (nothing to validate or bind).
  if (count == 0) {
    HeatWhisperSafeguards cleared{};
    cleared.version = 0;  // "no valid record"; same as ControlGrant invalidate
    return commit_safeguards_(cleared, 0, true);
  }

  if (entries == nullptr) return false;
  const HwModel *am = active_model();
  if (am == nullptr) return false;

  HeatWhisperSafeguards next{};
  next.version = 1;
  std::strncpy(next.model, am->name, sizeof(next.model) - 1);
  next.model[sizeof(next.model) - 1] = '\0';
  next.count = count;

  // Carry latches forward only when the previous record is bound to the same
  // active model; latches are model-scoped and must not leak across models.
  HeatWhisperSafeguards prev{};
  {
    HW_STATE_LOCK();
    prev = saved_safeguards_;
  }
  const bool same_model = std::strcmp(prev.model, am->name) == 0;
  for (uint16_t i = 0; i < count; i++) {
    const SafeguardConfig &e = entries[i];
    if (!valid_timeout_sec_(e.timeout_sec)) return false;
    if (!safeguard_fallback_allowed(e.addr, e.fallback_raw)) return false;
    for (uint16_t k = 0; k < i; k++) {
      if (next.entries[k].addr == e.addr) return false;  // duplicate address
    }
    next.entries[i].addr = e.addr;
    next.entries[i].fallback_raw = e.fallback_raw;
    next.entries[i].timeout_sec = e.timeout_sec;
    uint8_t latched = 0;
    if (same_model) {
      for (uint16_t k = 0; k < prev.count; k++) {
        if (prev.entries[k].addr == e.addr && prev.entries[k].latched != 0) {
          latched = 1;
          break;
        }
      }
      HW_STATE_LOCK();
      for (const auto &rt : safeguards_) {
        if (rt.addr == e.addr && rt.timer.latched()) latched = 1;
      }
    }
    next.entries[i].latched = latched;
    next.entries[i].reserved = 0;
  }

  return commit_safeguards_(next, 0, true);
}

void HeatWhisperComponent::load_safeguards_() {
  HeatWhisperSafeguards stored{};
  ESPPreferenceObject pref =
      global_preferences->make_preference<HeatWhisperSafeguards>(HW_SAFEGUARD_TYPE, true);
  bool loaded = pref.load(&stored);
  bool usable = loaded && valid_stored_safeguards_(stored);

  {
    HW_STATE_LOCK();
    saved_safeguards_ = usable ? stored : HeatWhisperSafeguards{};
  }
  if (!usable) {
    HW_STATE_LOCK();
    safeguards_.clear();
    safeguard_blocked_.clear();
    return;
  }

  bool control = control_enabled();
  const HwModel *am = active_model();
  std::vector<SafeguardRuntime> runtime;
  std::vector<uint16_t> blocked;
  if (control && am != nullptr && std::strcmp(am->name, stored.model) == 0) {
    HeatWhisperSelection sel{};
    bool has_sel = false;
    {
      HW_STATE_LOCK();
      has_sel = has_saved_sel_;
      sel = saved_sel_;
    }
    if (has_sel) {
      for (uint16_t i = 0; i < sel.count && i < HW_MAX_SELECTION; i++) {
        uint16_t addr = sel.addrs[i];
        if (sel.is_ro(i)) continue;  // read-only exposure has no write path to guard
        const HwMeta *meta = meta_for(addr);
        if (meta == nullptr || safety::effective_tier(addr, meta->rw) == HW_TIER_RO) continue;
        const SafeguardStoredEntry *se = nullptr;
        for (uint16_t k = 0; k < stored.count; k++) {
          if (stored.entries[k].addr == addr) {
            se = &stored.entries[k];
            break;
          }
        }
        if (se == nullptr) continue;
        const bool valid = valid_timeout_sec_(se->timeout_sec) &&
                           safeguard_fallback_allowed(addr, se->fallback_raw);
        if (!valid) {
          // A latched entry whose config became invalid can no longer authorize
          // a restoration, but its latch must still reject external writes.
          if (se->latched != 0) blocked.push_back(addr);
          continue;
        }
        SafeguardRuntime rt;
        rt.addr = addr;
        rt.fallback_raw = se->fallback_raw;
        rt.timeout_sec = se->timeout_sec;
        rt.timer.configure(se->fallback_raw, se->timeout_sec, se->latched != 0);
        runtime.push_back(rt);
      }
    }
  }
  {
    HW_STATE_LOCK();
    safeguards_ = std::move(runtime);
    safeguard_blocked_ = std::move(blocked);
  }
}

bool HeatWhisperComponent::prune_safeguards_for_selection_() {
  HW_SAFEGUARD_SAVE_LOCK();
  HeatWhisperSafeguards cur{};
  HeatWhisperSelection sel{};
  bool has_sel = false;
  {
    HW_STATE_LOCK();
    cur = saved_safeguards_;
    has_sel = has_saved_sel_;
    sel = saved_sel_;
  }
  if (cur.count == 0 || !has_sel) return true;

  HeatWhisperSafeguards next = cur;
  uint16_t w = 0;
  for (uint16_t i = 0; i < cur.count; i++) {
    uint16_t addr = cur.entries[i].addr;
    bool writable = false;
    for (uint16_t k = 0; k < sel.count && k < HW_MAX_SELECTION; k++) {
      if (sel.addrs[k] != addr || sel.is_ro(k)) continue;
      const HwMeta *meta = meta_for(addr);
      writable = meta != nullptr && safety::effective_tier(addr, meta->rw) != HW_TIER_RO;
      break;
    }
    if (!writable) continue;
    next.entries[w++] = cur.entries[i];
  }
  if (w == cur.count) return true;  // nothing to prune
  next.count = w;
  return commit_safeguards_(next, 0, true);
}

void HeatWhisperComponent::observe_safeguard_(uint16_t addr, int32_t raw, uint32_t now_ms) {
  bool newly_latched = false;
  bool cancel_restore = false;
  {
    HW_STATE_LOCK();
    for (auto &rt : safeguards_) {
      if (rt.addr != addr) continue;
      newly_latched = rt.timer.observe(raw, now_ms);
      if (rt.timer.latched() && raw == rt.fallback_raw) {
        rt.restore = RestorePhase::IDLE;
        rt.restore_delayed = false;
        cancel_restore = true;
      }
      break;
    }
  }
  if (cancel_restore) writes_.cancel_safeguard_restore(addr);
  if (newly_latched) {
    ESP_LOGW("heatwhisper", "Safeguard latched register %u after unknown or continuous override", addr);
    (void) persist_safeguard_latch_(addr, true);
  }
  publish_safeguard_diagnostics_();
}

QueueResult HeatWhisperComponent::queue_safeguard_restore_(SafeguardRuntime &rt, uint32_t now_ms,
                                                            bool automatic) {
  QueueResult res = queue_write(rt.addr, rt.fallback_raw, true, WriteSource::SAFEGUARD_RESTORE);
  const bool accepted = res == QueueResult::ENQUEUED || res == QueueResult::COALESCED ||
                        res == QueueResult::EVICTED_OLDEST || res == QueueResult::SKIPPED_DUPE;
  const bool satisfied = res == QueueResult::CANCELLED || res == QueueResult::SKIPPED_NOOP;
  if (satisfied) writes_.cancel_safeguard_restore(rt.addr);
  {
    HW_STATE_LOCK();
    rt.restore = accepted ? RestorePhase::QUEUED
                          : (automatic ? RestorePhase::IDLE : RestorePhase::FAILED);
    rt.restore_delayed = !accepted && automatic;
    rt.restore_retry_since_ms = now_ms;
  }
  return res;
}

void HeatWhisperComponent::tick_safeguards_(uint32_t now_ms) {
  for (auto &rt : safeguards_) {
    bool newly_latched = false;
    {
      HW_STATE_LOCK();
      newly_latched = rt.timer.tick(now_ms);
    }
    if (newly_latched) {
      ESP_LOGW("heatwhisper", "Safeguard timeout latched register %u", rt.addr);
      (void) persist_safeguard_latch_(rt.addr, true);
    }

    bool confirmation_timeout = false;
    {
      HW_STATE_LOCK();
      if (rt.restore == RestorePhase::SENT &&
          static_cast<uint32_t>(now_ms - rt.restore_sent_ms) >= kWriteConfirmTimeoutMs) {
        rt.restore = RestorePhase::FAILED;
        rt.restore_delayed = false;
        confirmation_timeout = true;
      }
    }
    if (confirmation_timeout) {
      ESP_LOGW("heatwhisper", "Safeguard restoration for register %u was not confirmed", rt.addr);
      continue;
    }

    bool attempt = false;
    {
      HW_STATE_LOCK();
      if (rt.timer.latched() && rt.timer.has_observation() &&
          rt.timer.observed_raw() != rt.fallback_raw && rt.restore == RestorePhase::IDLE) {
        if (!rt.restore_delayed ||
            static_cast<uint32_t>(now_ms - rt.restore_retry_since_ms) >= 1000) {
          rt.restore_delayed = false;
          attempt = true;
        }
      }
    }
    if (!attempt) continue;
    if (!register_write_allowed(rt.addr)) {
      HW_STATE_LOCK();
      rt.restore_delayed = true;
      rt.restore_retry_since_ms = now_ms;
      continue;
    }
    (void) queue_safeguard_restore_(rt, now_ms, true);
  }
  publish_safeguard_diagnostics_();
}

void HeatWhisperComponent::on_safeguard_restore_sent_(uint16_t addr, uint32_t now_ms) {
  {
    HW_STATE_LOCK();
    for (auto &rt : safeguards_) {
      if (rt.addr != addr || rt.restore != RestorePhase::QUEUED) continue;
      rt.restore = RestorePhase::SENT;
      rt.restore_sent_ms = now_ms;
      rt.restore_delayed = false;
      break;
    }
  }
  publish_safeguard_diagnostics_();
}

void HeatWhisperComponent::on_safeguard_restore_failed_(uint16_t addr, uint32_t now_ms,
                                                        bool transmitted) {
  {
    HW_STATE_LOCK();
    for (auto &rt : safeguards_) {
      if (rt.addr != addr) continue;
      if (transmitted && rt.restore == RestorePhase::SENT) {
        rt.restore = RestorePhase::FAILED;
        rt.restore_delayed = false;
      } else if (!transmitted && rt.restore == RestorePhase::QUEUED) {
        rt.restore = RestorePhase::IDLE;
        rt.restore_delayed = true;
        rt.restore_retry_since_ms = now_ms;
      }
      break;
    }
  }
  publish_safeguard_diagnostics_();
}

SafeguardRecoveryResult HeatWhisperComponent::safeguard_recovery_action(uint16_t addr) {
  SafeguardRuntime *rt = nullptr;
  bool blocked = false;
  {
    HW_STATE_LOCK();
    for (auto &candidate : safeguards_) {
      if (candidate.addr == addr) {
        rt = &candidate;
        break;
      }
    }
    for (uint16_t b : safeguard_blocked_) {
      if (b == addr) blocked = true;
    }
  }
  if (rt == nullptr) return blocked ? SafeguardRecoveryResult::NOT_READY
                                    : SafeguardRecoveryResult::NOT_LATCHED;

  bool latched = false, has_observation = false, safe_observation = false;
  RestorePhase restore = RestorePhase::IDLE;
  {
    HW_STATE_LOCK();
    latched = rt->timer.latched();
    has_observation = rt->timer.has_observation();
    safe_observation = has_observation && rt->timer.observed_raw() == rt->fallback_raw;
    restore = rt->restore;
  }
  if (!latched) return SafeguardRecoveryResult::NOT_LATCHED;
  if (!has_observation) return SafeguardRecoveryResult::NOT_READY;
  if (!safe_observation && restore != RestorePhase::FAILED) return SafeguardRecoveryResult::BUSY;

  auto policy_result = [this, addr]() {
    if (!control_enabled() || model_reboot_required() || !model_known())
      return SafeguardRecoveryResult::UNAUTHORIZED;
    if (!bus_healthy()) return SafeguardRecoveryResult::NOT_READY;
    if (!register_write_allowed(addr)) return SafeguardRecoveryResult::UNAUTHORIZED;
    return SafeguardRecoveryResult::RESET;
  };
  SafeguardRecoveryResult policy = policy_result();
  if (policy != SafeguardRecoveryResult::RESET) return policy;

  if (safe_observation) {
    SafeguardRecoveryResult result = SafeguardRecoveryResult::RESET;
    {
      HW_SAFEGUARD_SAVE_LOCK();
      if (!persist_safeguard_latch_locked_(addr, false)) {
        result = SafeguardRecoveryResult::SAVE_FAILED;
      } else {
        bool cleared = false;
        bool still_latched = true;
        {
          HW_STATE_LOCK();
          cleared = rt->timer.clear_latch();
          still_latched = rt->timer.latched();
          if (cleared) {
            rt->restore = RestorePhase::IDLE;
            rt->restore_delayed = false;
          }
        }
        if (!cleared) {
          if (!still_latched) {
            result = SafeguardRecoveryResult::NOT_LATCHED;
          } else {
            result = persist_safeguard_latch_locked_(addr, true)
                         ? SafeguardRecoveryResult::NOT_READY
                         : SafeguardRecoveryResult::SAVE_FAILED;
          }
        }
      }
    }
    if (result == SafeguardRecoveryResult::RESET) writes_.cancel_safeguard_restore(addr);
    publish_safeguard_diagnostics_();
    return result;
  }

  QueueResult res = queue_safeguard_restore_(*rt, millis(), false);
  publish_safeguard_diagnostics_();
  if (res == QueueResult::ENQUEUED || res == QueueResult::COALESCED ||
      res == QueueResult::EVICTED_OLDEST || res == QueueResult::SKIPPED_DUPE) {
    return SafeguardRecoveryResult::RETRY_QUEUED;
  }
  if (res == QueueResult::DROPPED_UNAUTHORIZED || res == QueueResult::DROPPED_UNWRITABLE ||
      res == QueueResult::DROPPED_LATCHED) {
    return SafeguardRecoveryResult::UNAUTHORIZED;
  }
  if (res == QueueResult::CANCELLED || res == QueueResult::SKIPPED_NOOP)
    return SafeguardRecoveryResult::NOT_READY;
  return SafeguardRecoveryResult::BUSY;
}

void HeatWhisperComponent::publish_safeguard_diagnostics_() {
  HW_SAFEGUARD_PUBLISH_LOCK();
  for (auto &rt : safeguards_) {
    const char *status = nullptr;
    {
      HW_STATE_LOCK();
      bool observation = rt.timer.has_observation();
      if (rt.timer.latched())
        observation = observation && rt.timer.observed_raw() == rt.fallback_raw;
      status = safeguard_status_text(rt.timer.phase(), rt.restore, observation,
                                     safeguard_persist_failed_);
      if (rt.published_status == status) continue;
      rt.published_status = status;
    }
    for (const auto &entity : safeguard_status_sensors_) {
      if (entity.first == rt.addr && entity.second != nullptr) {
        entity.second->publish_state(status);
        break;
      }
    }
  }
}

}  // namespace heatwhisper
}  // namespace esphome
