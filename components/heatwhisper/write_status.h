// components/heatwhisper/write_status.h — most recent write lifecycle event,
// host-compilable and independent of ESPHome.
#pragma once
#include <stdint.h>
namespace esphome {
namespace heatwhisper {
enum class WriteStatus : uint8_t { NONE, PENDING, SENT, ACCEPTED, CONFIRMED, FAILED };
class WriteStatusTracker {
 public:
  void begin(uint16_t addr, int32_t expected_raw = 0, bool match_value = true) {
    addr_ = addr;
    expected_raw_ = expected_raw;
    match_value_ = match_value;
    status_ = WriteStatus::PENDING;
    has_deadline_ = false;
  }
  void sent(uint32_t now_ms = 0, uint32_t timeout_ms = 0) {
    if (status_ == WriteStatus::PENDING) {
      status_ = WriteStatus::SENT;
      sent_ms_ = now_ms;
      timeout_ms_ = timeout_ms;
      has_deadline_ = timeout_ms > 0;
    }
  }
  void accepted(uint32_t now_ms = 0, uint32_t timeout_ms = 0) {
    if (status_ == WriteStatus::SENT) {
      status_ = WriteStatus::ACCEPTED;
      sent_ms_ = now_ms;
      timeout_ms_ = timeout_ms;
      has_deadline_ = timeout_ms > 0;
    }
  }
  void confirmed(uint16_t addr, int32_t observed_raw) {
    if (addr_ == addr && (status_ == WriteStatus::SENT || status_ == WriteStatus::ACCEPTED) &&
        (!match_value_ || observed_raw == expected_raw_)) {
      status_ = WriteStatus::CONFIRMED;
      has_deadline_ = false;
    }
  }
  void tick(uint32_t now_ms) {
    if ((status_ == WriteStatus::SENT || status_ == WriteStatus::ACCEPTED) && has_deadline_ &&
        (now_ms - sent_ms_) >= timeout_ms_) {
      status_ = WriteStatus::FAILED;
      has_deadline_ = false;
    }
  }
  void failed() {
    if (status_ != WriteStatus::NONE && status_ != WriteStatus::CONFIRMED) {
      status_ = WriteStatus::FAILED;
      has_deadline_ = false;
    }
  }
  WriteStatus status() const { return status_; }
  uint16_t addr() const { return addr_; }

 private:
  WriteStatus status_{WriteStatus::NONE};
  uint16_t addr_{0};
  int32_t expected_raw_{0};
  bool match_value_{true};
  uint32_t sent_ms_{0};
  uint32_t timeout_ms_{0};
  bool has_deadline_{false};
};
}  // namespace heatwhisper
}  // namespace esphome
