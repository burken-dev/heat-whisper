// components/heatwhisper/write_queue.h — EEPROM-safe write queue with
// no-op deduplication and pending-write coalescing, no ESPHome deps.
#pragma once
#include "nibe.h"
#include <stddef.h>
#include <stdint.h>
#include <deque>
#include <utility>
#include <vector>
namespace esphome {
namespace heatwhisper {
enum class WriteSource : uint8_t { EXTERNAL_WRITE = 0, SAFEGUARD_RESTORE = 1 };
struct WriteRequest {
  uint16_t addr;
  int32_t raw;
  bool dedupe{true};
  WriteSource source{WriteSource::EXTERNAL_WRITE};
};
enum class QueueResult : uint8_t {
  ENQUEUED = 0,
  COALESCED,
  CANCELLED,
  SKIPPED_NOOP,
  SKIPPED_DUPE,
  DROPPED_UNWRITABLE,
  EVICTED_OLDEST,
  DROPPED_FULL,
  DROPPED_UNAUTHORIZED,
  DROPPED_LATCHED,
};
class WriteQueue {
 public:
  static constexpr size_t kMaxPending = 4;
  static constexpr uint32_t kMinWriteIntervalMs = 60000;

  bool is_cooling_down(uint16_t addr, uint32_t now_ms) const {
    for (const auto &kv : last_tx_ms_) {
      if (kv.first == addr) {
        return static_cast<uint32_t>(now_ms - kv.second) < kMinWriteIntervalMs;
      }
    }
    return false;
  }

  void mark_transmitted(uint16_t addr, uint32_t now_ms) {
    for (auto &kv : last_tx_ms_) {
      if (kv.first == addr) {
        kv.second = now_ms;
        return;
      }
    }
    last_tx_ms_.push_back({addr, now_ms});
  }

  void clear_cooldown(uint16_t addr) {
    for (size_t i = 0; i < last_tx_ms_.size(); i++) {
      if (last_tx_ms_[i].first == addr) {
        last_tx_ms_.erase(last_tx_ms_.begin() + (ptrdiff_t) i);
        return;
      }
    }
  }

  bool pop_ready(uint32_t now_ms, WriteRequest *out) {
    for (size_t i = last_tx_ms_.size(); i > 0; i--) {
      if (static_cast<uint32_t>(now_ms - last_tx_ms_[i - 1].second) >= kMinWriteIntervalMs) {
        last_tx_ms_.erase(last_tx_ms_.begin() + (ptrdiff_t) (i - 1));
      }
    }
    // Eligible safeguard restorations go first, then ordinary requests; both
    // retain the existing dedupe/cooldown handling.
    for (int pass = 0; pass < 2; pass++) {
      WriteSource want = (pass == 0) ? WriteSource::SAFEGUARD_RESTORE : WriteSource::EXTERNAL_WRITE;
      for (size_t i = 0; i < pending_.size(); i++) {
        if (pending_[i].source != want) continue;
        if (!pending_[i].dedupe || !is_cooling_down(pending_[i].addr, now_ms)) {
          if (out != nullptr) *out = pending_[i];
          WriteRequest popped = pending_[i];
          pending_.erase(pending_.begin() + (ptrdiff_t) i);
          if (popped.dedupe) mark_transmitted(popped.addr, now_ms);
          return true;
        }
      }
    }
    return false;
  }

  // Remove every queued, non-transmitted restoration for addr; report whether
  // anything was removed. Ordinary entries are never touched.
  bool cancel_safeguard_restore(uint16_t addr) {
    bool removed = false;
    for (size_t i = 0; i < pending_.size();) {
      if (pending_[i].addr == addr && pending_[i].source == WriteSource::SAFEGUARD_RESTORE) {
        pending_.erase(pending_.begin() + (ptrdiff_t) i);
        removed = true;
      } else {
        i++;
      }
    }
    return removed;
  }

  void record_known(uint16_t addr, int32_t raw) {
    for (auto &kv : last_raw_) {
      if (kv.first == addr) {
        kv.second = raw;
        return;
      }
    }
    last_raw_.push_back({addr, raw});
  }

  bool lookup_known(uint16_t addr, int32_t *out) const {
    for (const auto &kv : last_raw_) {
      if (kv.first == addr) {
        if (out != nullptr) *out = kv.second;
        return true;
      }
    }
    return false;
  }

  QueueResult enqueue(uint16_t addr, int32_t raw, bool dedupe = true, bool in_flight = false,
                      WriteSource source = WriteSource::EXTERNAL_WRITE) {
    if (!nibe::is_writable(addr)) return QueueResult::DROPPED_UNWRITABLE;
    const size_t start = (in_flight && !pending_.empty()) ? 1 : 0;
    const bool restore = (source == WriteSource::SAFEGUARD_RESTORE);
    if (dedupe) {
      bool has_base = false;
      int32_t base_raw = 0;
      bool base_is_inflight = false;
      if (start == 1 && pending_[0].addr == addr) {
        has_base = true;
        base_raw = pending_[0].raw;
        base_is_inflight = true;
      } else {
        has_base = lookup_known(addr, &base_raw);
      }
      for (size_t i = start; i < pending_.size(); i++) {
        if (pending_[i].addr != addr) continue;
        // A queued restoration is authoritative: nothing may overwrite or evict it.
        if (pending_[i].source == WriteSource::SAFEGUARD_RESTORE) {
          return QueueResult::SKIPPED_DUPE;
        }
        if (pending_[i].raw == raw) {
          if (restore) pending_[i].source = WriteSource::SAFEGUARD_RESTORE;
          return QueueResult::SKIPPED_DUPE;
        }
        if (has_base && base_raw == raw) {
          pending_.erase(pending_.begin() + (ptrdiff_t) i);
          return QueueResult::CANCELLED;
        }
        pending_[i].raw = raw;
        if (restore) pending_[i].source = WriteSource::SAFEGUARD_RESTORE;
        return QueueResult::COALESCED;
      }
      if (has_base && base_raw == raw) {
        return base_is_inflight ? QueueResult::SKIPPED_DUPE : QueueResult::SKIPPED_NOOP;
      }
    }
    bool evicted = false;
    if (pending_.size() >= kMaxPending) {
      // Evict the oldest eligible ordinary request; never a restoration or
      // an in-flight entry. Report full when none is evictable.
      for (size_t i = start; i < pending_.size(); i++) {
        if (pending_[i].source == WriteSource::EXTERNAL_WRITE) {
          pending_.erase(pending_.begin() + (ptrdiff_t) i);
          evicted = true;
          break;
        }
      }
      if (!evicted) return QueueResult::DROPPED_FULL;
    }
    pending_.push_back({addr, raw, dedupe, source});
    return evicted ? QueueResult::EVICTED_OLDEST : QueueResult::ENQUEUED;
  }

  bool empty() const { return pending_.empty(); }
  size_t size() const { return pending_.size(); }
  const WriteRequest &front() const { return pending_.front(); }

  void pop_sent() {
    if (!pending_.empty()) pending_.pop_front();
  }

  void pop_failed() {
    if (!pending_.empty()) pending_.pop_front();
  }

 private:
  std::deque<WriteRequest> pending_;
  std::vector<std::pair<uint16_t, int32_t>> last_raw_;
  std::vector<std::pair<uint16_t, uint32_t>> last_tx_ms_;
};
}  // namespace heatwhisper
}  // namespace esphome
