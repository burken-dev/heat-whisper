// components/heatwhisper/control_grant.h — persisted control grant validation
// and effective write policy. No ESPHome dependencies: host-compilable seam.
#pragma once
#include <cstdint>
#include <cstring>

namespace esphome {
namespace heatwhisper {

enum class SecurityProfile : uint8_t { FACTORY, ADOPTED };
enum class SecurityMode : uint8_t { FACTORY, ADOPTED, CONTROL };

static constexpr uint32_t kControlGrantVersion = 1;

// Only this grant is persisted. Mode is always derived from the compiled
// profile, active model/protocol, and grant; firmware version is deliberately
// absent so a matching adopted OTA preserves control.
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

inline SecurityMode effective_mode(SecurityProfile profile, const ControlGrant *grant,
                                   bool model_matches, bool protocol_matches) {
  if (profile == SecurityProfile::FACTORY) return SecurityMode::FACTORY;
  if (!grant_valid(grant) || grant->pending_reboot != 0) return SecurityMode::ADOPTED;
  if (!model_matches || !protocol_matches) return SecurityMode::ADOPTED;
  return SecurityMode::CONTROL;
}

inline bool can_write(SecurityMode mode, bool model_known, bool bus_healthy, uint8_t rw) {
  return mode == SecurityMode::CONTROL && model_known && bus_healthy && rw != 0;
}

}  // namespace heatwhisper
}  // namespace esphome
