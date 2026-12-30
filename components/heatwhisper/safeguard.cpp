// components/heatwhisper/safeguard.cpp — safeguard persistence, strict
// fallback validation, and the external-write latch gate. Runtime restoration
// (readback observation, restore scheduling, recovery) is Task 4.
#include "heatwhisper.h"
#include <cstdlib>
#include <cstring>

namespace esphome {
namespace heatwhisper {

namespace {
constexpr uint16_t kMaxSafeguardEntries = 50;

// Select options are encoded as "raw:label;raw:label". Parse the leading
// integer before each ':' and compare to the requested raw fallback (mirrors
// parse_opts in heatwhisper.cpp).
bool select_declares_raw_(const char *opts, int32_t raw) {
  if (opts == nullptr) return false;
  for (const char *p = opts; *p;) {
    const char *colon = std::strchr(p, ':');
    if (colon == nullptr) break;
    if (colon > p && std::strtol(p, nullptr, 10) == static_cast<long>(raw)) {
      return true;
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
  for (const auto &e : safeguards_) {
    if (e.addr == addr) return e.timer.external_write_allowed();
  }
  return true;
}

bool HeatWhisperComponent::persist_safeguards_() {
  ESPPreferenceObject pref =
      global_preferences->make_preference<HeatWhisperSafeguards>(HW_SAFEGUARD_TYPE, true);
  bool ok = pref.save(&saved_safeguards_);
  if (ok) sync_preferences_();
  safeguard_persist_failed_ = !ok;
  return ok;
}

bool HeatWhisperComponent::save_safeguards(const SafeguardConfig *entries, uint16_t count) {
  const HwModel *am = active_model();
  if (am == nullptr) return false;
  if (count > kMaxSafeguardEntries) return false;
  if (count > 0 && entries == nullptr) return false;

  HeatWhisperSafeguards next{};
  next.version = 1;
  std::strncpy(next.model, am->name, sizeof(next.model) - 1);
  next.model[sizeof(next.model) - 1] = '\0';
  next.count = count;

  // Carry latches forward by address from the currently saved record.
  HeatWhisperSafeguards prev{};
  {
    HW_STATE_LOCK();
    prev = saved_safeguards_;
  }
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
    for (uint16_t k = 0; k < prev.count; k++) {
      if (prev.entries[k].addr == e.addr && prev.entries[k].latched != 0) {
        latched = 1;
        break;
      }
    }
    next.entries[i].latched = latched;
    next.entries[i].reserved = 0;
  }

  // Swap in the new record only after a successful persist; a failed save must
  // leave the previous saved configuration and active runtime untouched.
  HeatWhisperSafeguards rollback{};
  {
    HW_STATE_LOCK();
    rollback = saved_safeguards_;
    saved_safeguards_ = next;
  }
  if (!persist_safeguards_()) {
    {
      HW_STATE_LOCK();
      saved_safeguards_ = rollback;
    }
    return false;
  }
  return true;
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
    return;
  }

  bool control = control_enabled();
  const HwModel *am = active_model();
  std::vector<SafeguardRuntime> runtime;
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
        if (!valid_timeout_sec_(se->timeout_sec)) continue;  // changed record; fail closed
        if (!safeguard_fallback_allowed(addr, se->fallback_raw)) continue;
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
  }
}

void HeatWhisperComponent::prune_safeguards_for_selection_() {
  HeatWhisperSafeguards cur{};
  HeatWhisperSelection sel{};
  bool has_sel = false;
  {
    HW_STATE_LOCK();
    cur = saved_safeguards_;
    has_sel = has_saved_sel_;
    sel = saved_sel_;
  }
  if (cur.count == 0 || !has_sel) return;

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
  if (w == cur.count) return;
  next.count = w;
  {
    HW_STATE_LOCK();
    saved_safeguards_ = next;
  }
  persist_safeguards_();
}

}  // namespace heatwhisper
}  // namespace esphome
