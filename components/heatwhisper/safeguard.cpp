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

// Persist a candidate to NVS, then commit the in-memory saved config and the
// persist-failure flag atomically under the lock. Snapshots (web thread) never
// observe a candidate that NVS rejected; failure leaves the saved config
// unchanged and only flips the failure flag.
bool HeatWhisperComponent::commit_safeguards_(const HeatWhisperSafeguards &candidate) {
  ESPPreferenceObject pref =
      global_preferences->make_preference<HeatWhisperSafeguards>(HW_SAFEGUARD_TYPE, true);
  bool ok = pref.save(&candidate);
  if (ok) sync_preferences_();
  {
    HW_STATE_LOCK();
    if (ok) saved_safeguards_ = candidate;
    safeguard_persist_failed_ = !ok;
  }
  return ok;
}

// Re-persist the current saved config (Task 4 live-latch extension point).
bool HeatWhisperComponent::persist_safeguards_() {
  HeatWhisperSafeguards current{};
  {
    HW_STATE_LOCK();
    current = saved_safeguards_;
  }
  return commit_safeguards_(current);
}

bool HeatWhisperComponent::save_safeguards(const SafeguardConfig *entries, uint16_t count) {
  if (count > kMaxSafeguardEntries) return false;

  // count 0 clears the record; permitted with entries == nullptr and even
  // without a known active model (nothing to validate or bind).
  if (count == 0) {
    HeatWhisperSafeguards cleared{};
    cleared.version = 0;  // "no valid record"; same as ControlGrant invalidate
    return commit_safeguards_(cleared);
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
    }
    next.entries[i].latched = latched;
    next.entries[i].reserved = 0;
  }

  return commit_safeguards_(next);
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
  return commit_safeguards_(next);
}

}  // namespace heatwhisper
}  // namespace esphome
