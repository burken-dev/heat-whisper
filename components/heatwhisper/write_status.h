// components/heatwhisper/write_status.h — most recent write lifecycle event,
// host-compilable and independent of ESPHome.
#pragma once
#include <stdint.h>
namespace esphome {
namespace heatwhisper {
enum class WriteStatus : uint8_t { NONE, PENDING, SENT, ACCEPTED, CONFIRMED, FAILED };
class WriteStatusTracker {
 public:
  void begin(uint16_t addr) {
    addr_ = addr;
    status_ = WriteStatus::PENDING;
  }
  void sent() {
    if (status_ == WriteStatus::PENDING) status_ = WriteStatus::SENT;
  }
  void accepted() {
    if (status_ == WriteStatus::SENT) status_ = WriteStatus::ACCEPTED;
  }
  void confirmed(uint16_t addr) {
    if (addr_ == addr && (status_ == WriteStatus::SENT || status_ == WriteStatus::ACCEPTED))
      status_ = WriteStatus::CONFIRMED;
  }
  void failed() {
    if (status_ != WriteStatus::NONE && status_ != WriteStatus::CONFIRMED)
      status_ = WriteStatus::FAILED;
  }
  WriteStatus status() const { return status_; }
  uint16_t addr() const { return addr_; }

 private:
  WriteStatus status_{WriteStatus::NONE};
  uint16_t addr_{0};
};
}  // namespace heatwhisper
}  // namespace esphome
