// components/heatwhisper/control_grant.h — persisted control grant validation
// and effective write policy. No ESPHome dependencies: host-compilable seam.
#pragma once
#include <cstdint>
#include <cstring>

namespace esphome {
namespace heatwhisper {

enum class SecurityProfile : uint8_t { UNIVERSAL, HARDENED };
enum class SecurityMode : uint8_t { UNCLAIMED, CLAIMED, CONTROL };

static constexpr uint32_t kControlGrantVersion = 1;

// Only this grant is persisted. Mode is always derived from whether the API
// encryption key is provisioned, active model/protocol, and grant; firmware
// version is deliberately absent so compatible updates preserve control.
struct ControlGrant {
  uint32_t version{1};
  uint8_t protocol{0};  // 0=nibe, 1=modbus (matches HeatWhisperMode.mode)
  char confirmed_model[24]{};
  uint8_t pending_reboot{0};
};
static_assert(sizeof(ControlGrant{}) == 32, "ControlGrant layout");

inline bool grant_valid(const ControlGrant *grant) {
  if (grant == nullptr) return false;
  if (grant->version != kControlGrantVersion) return false;
  if (grant->protocol > 1 || grant->pending_reboot > 1) return false;
  if (grant->confirmed_model[0] == '\0') return false;
  return grant->confirmed_model[sizeof(grant->confirmed_model) - 1] == '\0';
}

inline SecurityMode effective_mode(bool api_provisioned, const ControlGrant *grant,
                                   bool model_matches, bool protocol_matches) {
  if (!api_provisioned) return SecurityMode::UNCLAIMED;
  if (!grant_valid(grant) || grant->pending_reboot != 0) return SecurityMode::CLAIMED;
  if (!model_matches || !protocol_matches) return SecurityMode::CLAIMED;
  return SecurityMode::CONTROL;
}

inline bool can_write(SecurityMode mode, bool model_known, bool bus_healthy, uint8_t rw) {
  return mode == SecurityMode::CONTROL && model_known && bus_healthy && rw != 0;
}

}  // namespace heatwhisper
}  // namespace esphome
