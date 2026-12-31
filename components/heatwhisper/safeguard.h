// components/heatwhisper/safeguard.h — opt-in per-register readback
// safeguards: inactive templates, strict CSV parsing, persisted layouts, and
// the single-register timer state machine. No ESPHome deps (host-compilable
// seam); no logging.
#pragma once
#include <cstddef>
#include <cstdint>
#include <string>

namespace esphome {
namespace heatwhisper {

// Timeout input bounds: whole minutes, no default.
static constexpr uint16_t kMinSafeguardTimeoutMinutes = 1;
static constexpr uint16_t kMaxSafeguardTimeoutMinutes = 43200;

// Runtime configuration of one active safeguard.
struct SafeguardConfig {
  uint16_t addr;
  int32_t fallback_raw;
  uint32_t timeout_sec;
};

// Built-in inactive template: register address + fallback raw value only.
// No timeout is prefilled.
struct HwSafeguardTemplate {
  uint16_t addr;
  int32_t fallback_raw;
};

// Exactly the six supported templates; `43005` (Degree Minutes) excluded.
static constexpr HwSafeguardTemplate HW_SAFEGUARD_TEMPLATES[] = {
    {47011, 0},
    {47041, 1},
    {47370, 1},
    {47371, 1},
    {47387, 1},
    {48132, 0},
};
static constexpr uint16_t HW_SAFEGUARD_TEMPLATES_N =
    sizeof(HW_SAFEGUARD_TEMPLATES) / sizeof(HW_SAFEGUARD_TEMPLATES[0]);

inline const HwSafeguardTemplate *safeguard_template_for(uint16_t addr) {
  for (uint16_t i = 0; i < HW_SAFEGUARD_TEMPLATES_N; i++) {
    if (HW_SAFEGUARD_TEMPLATES[i].addr == addr) {
      return &HW_SAFEGUARD_TEMPLATES[i];
    }
  }
  return nullptr;
}

enum class SafeguardParseError : uint8_t {
  OK = 0,
  BAD_TOKEN = 1,
  UNKNOWN_ADDR = 2,
  DUPLICATE_ADDR = 3,
  TOO_MANY = 4,
};

// Parse comma-separated `<addr>:<fallback_raw>:<timeout_minutes>` tokens.
// Strict integer parsing: no silent clamping, no leading '+', overflow and
// out-of-range values are rejected. Empty input is a valid zero-count config.
template <typename KnownFn>
inline SafeguardParseError parse_safeguards_csv(
    const std::string &csv, KnownFn is_known, SafeguardConfig *out,
    uint16_t *count_out, uint16_t max_count, std::string *bad_token_out) {
  // Strict decimal parse of an optionally-negative integer into an int64.
  auto parse_i64 = [](const std::string &s, int64_t *v) -> bool {
    if (s.empty()) return false;
    size_t i = 0;
    bool neg = false;
    if (s[0] == '-') {
      neg = true;
      i = 1;
    }
    if (i >= s.size()) return false;
    int64_t acc = 0;
    for (; i < s.size(); i++) {
      char c = s[i];
      if (c < '0' || c > '9') return false;
      int64_t d = c - '0';
      if (acc > (INT64_MAX - d) / 10) return false;  // overflow
      acc = acc * 10 + d;
    }
    *v = neg ? -acc : acc;
    return true;
  };

  uint16_t count = 0;
  for (size_t i = 0; i <= csv.size();) {
    size_t j = csv.find(',', i);
    if (j == std::string::npos) j = csv.size();
    std::string tok = csv.substr(i, j - i);
    i = j + 1;
    if (tok.empty()) continue;

    // Exactly two colons: addr : fallback_raw : timeout_minutes.
    size_t c1 = tok.find(':');
    size_t c2 = c1 == std::string::npos ? std::string::npos
                                        : tok.find(':', c1 + 1);
    if (c1 == std::string::npos || c2 == std::string::npos ||
        tok.find(':', c2 + 1) != std::string::npos) {
      if (bad_token_out != nullptr) *bad_token_out = tok;
      return SafeguardParseError::BAD_TOKEN;
    }
    std::string addr_str = tok.substr(0, c1);
    std::string fallback_str = tok.substr(c1 + 1, c2 - c1 - 1);
    std::string timeout_str = tok.substr(c2 + 1);

    int64_t addr_v = 0, fallback_v = 0, timeout_v = 0;
    if (!parse_i64(addr_str, &addr_v) || addr_v < 1 || addr_v > 65535) {
      if (bad_token_out != nullptr) *bad_token_out = tok;
      return SafeguardParseError::BAD_TOKEN;
    }
    if (!parse_i64(fallback_str, &fallback_v) || fallback_v < INT32_MIN ||
        fallback_v > INT32_MAX) {
      if (bad_token_out != nullptr) *bad_token_out = tok;
      return SafeguardParseError::BAD_TOKEN;
    }
    if (!parse_i64(timeout_str, &timeout_v) ||
        timeout_v < kMinSafeguardTimeoutMinutes ||
        timeout_v > kMaxSafeguardTimeoutMinutes) {
      if (bad_token_out != nullptr) *bad_token_out = tok;
      return SafeguardParseError::BAD_TOKEN;
    }

    uint16_t addr = static_cast<uint16_t>(addr_v);
    if (!is_known(addr)) {
      if (bad_token_out != nullptr) *bad_token_out = addr_str;
      return SafeguardParseError::UNKNOWN_ADDR;
    }
    for (uint16_t k = 0; k < count; k++) {
      if (out[k].addr == addr) {
        if (bad_token_out != nullptr) *bad_token_out = addr_str;
        return SafeguardParseError::DUPLICATE_ADDR;
      }
    }
    if (count >= max_count) {
      return SafeguardParseError::TOO_MANY;
    }
    out[count].addr = addr;
    out[count].fallback_raw = static_cast<int32_t>(fallback_v);
    out[count].timeout_sec = static_cast<uint32_t>(timeout_v) * uint32_t{60};
    count++;
  }
  if (count_out != nullptr) *count_out = count;
  return SafeguardParseError::OK;
}

// Persisted NVS record for one safeguard. Runtime timestamps and restoration
// state are deliberately not persisted.
struct SafeguardStoredEntry {
  uint16_t addr;
  uint8_t latched;
  uint8_t reserved;
  int32_t fallback_raw;
  uint32_t timeout_sec;
};
static_assert(sizeof(SafeguardStoredEntry{}) == 12, "SafeguardStoredEntry layout");

struct HeatWhisperSafeguards {
  uint32_t version{1};
  uint16_t count{0};
  uint16_t reserved{0};
  char model[24]{};
  SafeguardStoredEntry entries[50];
};
static_assert(sizeof(HeatWhisperSafeguards{}) == 632, "HeatWhisperSafeguards layout");

// Safeguard phases: the single-register continuous-override state machine.
enum class SafeguardPhase : uint8_t {
  UNINITIALIZED = 0,
  SAFE = 1,
  OVERRIDE = 2,
  LATCHED = 3,
};

// Restoration state, shared with runtime snapshots and the write queue.
enum class RestorePhase : uint8_t {
  IDLE = 0,
  QUEUED = 1,
  SENT = 2,
  FAILED = 3,
};

// For LATCHED + IDLE, `has_observation` means a fallback observation (reset
// available); without one, restoration is still pending. Other phases use the
// actual observation flag only to report UNINITIALIZED.
inline const char *safeguard_status_text(SafeguardPhase phase, RestorePhase restore,
                                         bool has_observation, bool persist_failed) {
  if (phase == SafeguardPhase::LATCHED) {
    if (persist_failed) return "latched: state save failed";
    switch (restore) {
      case RestorePhase::QUEUED: return "latched: restore queued";
      case RestorePhase::SENT: return "latched: restore sent";
      case RestorePhase::FAILED: return "latched: restore failed";
      case RestorePhase::IDLE:
        return has_observation ? "latched: reset available" : "latched: restore pending";
    }
  }
  switch (phase) {
    case SafeguardPhase::UNINITIALIZED: return "waiting for readback";
    case SafeguardPhase::SAFE: return "safe";
    case SafeguardPhase::OVERRIDE: return "override active";
    case SafeguardPhase::LATCHED: break;
  }
  return "waiting for readback";
}

// Single-register override timer. All elapsed-time arithmetic is rollover-safe
// unsigned subtraction; the deadline is `override_since_ms + timeout_sec*1000`.
class SafeguardTimer {
 public:
  void configure(int32_t fallback_raw, uint32_t timeout_sec, bool latched) {
    fallback_raw_ = fallback_raw;
    timeout_sec_ = timeout_sec;
    has_observation_ = false;
    observed_raw_ = 0;
    override_since_ms_ = 0;
    phase_ = latched ? SafeguardPhase::LATCHED : SafeguardPhase::UNINITIALIZED;
  }

  // Record an authoritative readback. Returns true only on a newly latched
  // transition (first non-fallback readback from UNINITIALIZED).
  bool observe(int32_t raw, uint32_t now_ms) {
    has_observation_ = true;
    observed_raw_ = raw;
    switch (phase_) {
      case SafeguardPhase::UNINITIALIZED:
        if (raw == fallback_raw_) {
          phase_ = SafeguardPhase::SAFE;
          return false;
        }
        phase_ = SafeguardPhase::LATCHED;
        return true;
      case SafeguardPhase::SAFE:
        if (raw != fallback_raw_) {
          phase_ = SafeguardPhase::OVERRIDE;
          override_since_ms_ = now_ms;
        }
        return false;
      case SafeguardPhase::OVERRIDE:
        if (raw == fallback_raw_) {
          phase_ = SafeguardPhase::SAFE;
          override_since_ms_ = 0;
        }
        // Non-fallback readbacks never move the original deadline.
        return false;
      case SafeguardPhase::LATCHED:
        return false;
    }
    return false;
  }

  // Returns true only on a newly latched transition (override deadline expiry).
  bool tick(uint32_t now_ms) {
    if (phase_ == SafeguardPhase::OVERRIDE &&
        (now_ms - override_since_ms_) >= timeout_sec_ * uint32_t{1000}) {
      phase_ = SafeguardPhase::LATCHED;
      return true;
    }
    return false;
  }

  // Succeeds only for a latched timer whose latest observation equals the
  // fallback. Enters SAFE; it does not start an override.
  bool clear_latch() {
    if (phase_ != SafeguardPhase::LATCHED || !has_observation_ ||
        observed_raw_ != fallback_raw_) {
      return false;
    }
    phase_ = SafeguardPhase::SAFE;
    override_since_ms_ = 0;
    return true;
  }

  bool external_write_allowed() const {
    return phase_ == SafeguardPhase::SAFE || phase_ == SafeguardPhase::OVERRIDE;
  }

  bool latched() const { return phase_ == SafeguardPhase::LATCHED; }
  bool has_observation() const { return has_observation_; }
  int32_t observed_raw() const { return observed_raw_; }
  SafeguardPhase phase() const { return phase_; }

  uint32_t remaining_seconds(uint32_t now_ms) const {
    if (phase_ != SafeguardPhase::OVERRIDE) return 0;
    uint32_t elapsed = now_ms - override_since_ms_;
    uint32_t deadline_ms = timeout_sec_ * uint32_t{1000};
    if (elapsed >= deadline_ms) return 0;
    uint32_t rem_ms = deadline_ms - elapsed;
    return (rem_ms + uint32_t{999}) / uint32_t{1000};  // ceil
  }

 private:
  SafeguardPhase phase_{SafeguardPhase::UNINITIALIZED};
  int32_t fallback_raw_{0};
  uint32_t timeout_sec_{0};
  uint32_t override_since_ms_{0};
  bool has_observation_{false};
  int32_t observed_raw_{0};
};

}  // namespace heatwhisper
}  // namespace esphome
