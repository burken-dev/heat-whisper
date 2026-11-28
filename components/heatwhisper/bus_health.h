// components/heatwhisper/bus_health.h — rollover-safe bus freshness tracking.
// No ESPHome dependencies: host-compilable seam.
#pragma once
#include <cstdint>

namespace esphome {
namespace heatwhisper {

class BusHealth {
 public:
  void record_success(uint32_t now_ms) {
    seen_ = true;
    last_success_ms_ = now_ms;
  }

  bool healthy(uint32_t now_ms, uint32_t timeout_ms) const {
    return seen_ && age_ms(now_ms) < timeout_ms;
  }

  bool seen() const { return seen_; }

  uint32_t age_ms(uint32_t now_ms) const { return now_ms - last_success_ms_; }

 private:
  bool seen_{false};
  uint32_t last_success_ms_{0};
};

}  // namespace heatwhisper
}  // namespace esphome
