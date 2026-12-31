// components/heatwhisper/nibe_bus.cpp — NIBE RS485 framing, telemetry fan-out & OTA alarm-251 recovery
#include "heatwhisper.h"
#include "esphome/core/hal.h"
#ifdef USE_LOGGER
#include "esphome/components/logger/logger.h"
#endif
#include <cmath>
#include <cstdio>
#include <vector>
namespace esphome {
namespace heatwhisper {
static std::string hw_hex(const uint8_t *d, size_t n) {
  char buf[8];
  std::string s;
  for (size_t i = 0; i < n && i < 24; i++) {
    snprintf(buf, sizeof(buf), "%02X ", d[i]);
    s += buf;
  }
  if (n > 24) s += "...";
  return s;
}
static bool wire_debug_enabled_() {
#if defined(USE_LOGGER) && defined(ESPHOME_LOG_HAS_DEBUG)
  return esphome::logger::global_logger != nullptr &&
         esphome::logger::global_logger->get_log_level("wire") >= ESPHOME_LOG_LEVEL_DEBUG;
#elif defined(USE_LOGGER)
  return false;
#elif defined(ESPHOME_LOG_HAS_DEBUG)
  return true;
#else
  return false;
#endif
}
void HeatWhisperComponent::tx_(const uint8_t *d, size_t len) {
  if (flow_pin_ != nullptr) flow_pin_->digital_write(true);
  write_array(d, len);
  flush();
  if (flow_pin_ != nullptr) {
    delayMicroseconds(1200);  // wait ~1.2ms at 9600 baud for shift register stop bit
    flow_pin_->digital_write(false);
  }
  if (wire_debug_enabled_()) {
    ESP_LOGD("wire", "TX: %s", hw_hex(d, len).c_str());
  }
}
void HeatWhisperComponent::process_nibe_rx_() {
  uint8_t b;
  while (available()) { read_byte(&b); rx_.push_back(b); }
  if (rx_.size() > 512) rx_.erase(rx_.begin(), rx_.begin() + (rx_.size() - 512));
  for (;;) {
    std::vector<uint8_t> f;
    uint8_t bad_len = 0, calc = 0, wire_crc = 0;
    std::vector<uint8_t> bad_frame;
    auto st = nibe::extract_frame(rx_, &f, &bad_len, &calc, &wire_crc, &bad_frame);
    if (st == nibe::FrameStatus::NEED_MORE) break;
    if (st == nibe::FrameStatus::BAD_LEN) {
      ESP_LOGW("wire", "DROP LEN>128: %02X", bad_len);
      continue;
    }
    if (st == nibe::FrameStatus::BAD_CRC) {
      ESP_LOGW("wire", "CRC FAIL: %s (calc=%02X wire=%02X)",
               hw_hex(bad_frame.data(), bad_frame.size()).c_str(), calc, wire_crc);
      continue;
    }
    if (wire_debug_enabled_()) {
      ESP_LOGD("wire", "RX: %s", hw_hex(f.data(), f.size()).c_str());
    }
    on_frame_(f.data(), f.size());
  }
}
void HeatWhisperComponent::push_priority_poll_(uint16_t addr) {
  for (uint16_t a : priority_polls_)
    if (a == addr) return;
  if (priority_polls_.size() >= 4) priority_polls_.pop_front();
  priority_polls_.push_back(addr);
}
void HeatWhisperComponent::on_frame_(const uint8_t *f, uint8_t n) {
  if (f != nullptr && f[2] == kModbus40Addr) {
    HW_STATE_LOCK();
    modbus40_seen_ = true;
  }
  if (f[2] == kModbus40Addr && f[3] == 0x69 && f[4] == 0x00) {
    if (!priority_polls_.empty()) {
      uint16_t addr = priority_polls_.front();
      priority_polls_.pop_front();
      uint8_t o[6];
      nibe::encode_poll(addr, o);
      tx_(o, 6);
    } else if (!polled_.empty()) {
      uint16_t addr = polled_[poll_idx_ % polled_.size()];
      poll_idx_ = (poll_idx_ + 1) % polled_.size();
      uint8_t o[6];
      nibe::encode_poll(addr, o);
      tx_(o, 6);
    } else {
      uint8_t empty_poll[4] = {0xC0, 0x69, 0x00, 0xA9};
      tx_(empty_poll, 4);
    }
  } else if (f[2] == kModbus40Addr && f[3] == 0x6B && f[4] == 0x00) {
    {
      HW_STATE_LOCK();
      modbus40_seen_ = true;
    }
    WriteRequest w{};
    uint32_t now = millis();
    if (writes_.pop_ready(now, &w)) {
      if (!register_write_allowed(w.addr)) {
        if (w.dedupe) writes_.clear_cooldown(w.addr);
        if (w.source == WriteSource::SAFEGUARD_RESTORE) {
          on_safeguard_restore_failed_(w.addr, now, false);
        } else {
          HW_STATE_LOCK();
          write_status_.begin(w.addr, w.raw, w.dedupe);
          write_status_.failed();
        }
        publish_write_diagnostics_();
        ESP_LOGW("heatwhisper", "Dropping unauthorized write addr %u before NIBE transmission", w.addr);
        send_ack_();
        return;
      }
      // A safeguard may have latched after this external request was queued;
      // repeat the latch gate before encoding. SAFEGUARD_RESTORE passes this
      // check (it already passed register_write_allowed above).
      if (w.source == WriteSource::EXTERNAL_WRITE && !safeguard_external_write_allowed(w.addr)) {
        if (w.dedupe) writes_.clear_cooldown(w.addr);
        {
          HW_STATE_LOCK();
          write_status_.begin(w.addr, w.raw, w.dedupe);
          write_status_.failed();
        }
        publish_write_diagnostics_();
        ESP_LOGW("heatwhisper", "Dropping latched external write addr %u before NIBE transmission", w.addr);
        send_ack_();
        return;
      }
      {
        HW_STATE_LOCK();
        write_status_.begin(w.addr, w.raw, w.dedupe);
      }
      uint8_t o[10];
      nibe::encode_write(w.addr, w.raw, o);
      tx_(o, 10);
      if (w.source == WriteSource::SAFEGUARD_RESTORE) on_safeguard_restore_sent_(w.addr, now);
      push_priority_poll_(w.addr);
      {
        HW_STATE_LOCK();
        write_status_.sent(now, kWriteConfirmTimeoutMs);
      }
      publish_write_diagnostics_();
    } else send_ack_();
  } else if (f[3] == 0x68 || f[3] == 0x6A || f[3] == 0x62 || f[3] == 0x6D) {
    if (f[2] != kModbus40Addr) return;
    send_ack_();
    if (f[3] == 0x6D) {
      std::string announced = nibe::parse_model(f, n);
      if (!announced.empty()) {
        std::string prev_cur;
        {
          HW_STATE_LOCK();
          model_ = announced;
          prev_cur = active_model_ != nullptr ? active_model_->name : "";
        }
        if (fallback_entities_) {
          bool known = activate_model_(model_);  // picker/grant metadata advances; fallback entities stay read-only
          if (known) refresh_saved_selection_();
          if (!prev_cur.empty() && model_ != prev_cur) revoke_control_grant();
          else (void) security_mode();  // confirm or invalidate a grant once the model becomes known
          bool saved = save_mode(0, model_.c_str());
          if (known && saved && !pending_model_reboot_) {
            pending_model_reboot_ = true;
            model_detected_ms_ = millis();
            ESP_LOGW("heatwhisper", "Detected NIBE model %s; rebooting shortly to expose model sensors",
                     model_.c_str());
          }
        } else if (model_ != prev_cur) {
          // Fail closed: model-specific entities keep their original metadata
          // until a reboot reloads the newly persisted model.
          {
            HW_STATE_LOCK();
            model_reboot_required_ = true;
          }
          revoke_control_grant();
          ESP_LOGW("heatwhisper", "Model changed %s -> %s; writes disabled until reboot",
                   prev_cur.c_str(), model_.c_str());
          save_mode(0, model_.c_str());
        } else {
          save_mode(0, model_.c_str());
        }
      }
    } else {
      if (nibe::decode_data_frame(
              f, n, [this](uint16_t addr) { return this->meta_for(addr); },
              [this](uint16_t addr, float v) { this->on_value(addr, v); })) {
        record_bus_success_();
        maybe_reset_ota_alarm_();
      }
    }
  } else if (f[3] == 0x6C && f[2] == kModbus40Addr) {
    send_ack_();
    if (n >= 7 && f[4] >= 1) {
      uint16_t waddr = 0;
      {
        HW_STATE_LOCK();
        if (f[5] != 0) {
          write_status_.accepted(millis(), kWriteConfirmTimeoutMs);
        } else {
          waddr = write_status_.addr();
          write_status_.failed();
        }
      }
      if (f[5] == 0) {
        writes_.clear_cooldown(waddr);
        on_safeguard_restore_failed_(waddr, millis(), true);
        ESP_LOGW("heatwhisper", "Pump rejected 0x6B write (0x6C status=0x00) for addr %u",
                 (unsigned) waddr);
      }
      publish_write_diagnostics_();
    }
    return;
  } else if (f[3] == 0xEE && f[2] == kModbus40Addr) {
    uint8_t r[7];
    nibe::build_modbus40_version(r);  // MODBUS40 v10 accessory version == C0 EE 03 0A 00 01 26
    tx_(r, 7);
    return;
  } else if (f[2] == kModbus40Addr) {
    send_ack_();
  }
}
void HeatWhisperComponent::set_poll_registers(const std::vector<uint16_t> &addrs) {
  for (uint16_t a : addrs) ensure_polled(a);
}
void HeatWhisperComponent::ensure_polled(uint16_t addr) {
  for (uint16_t a : polled_)
    if (a == addr) return;
  polled_.push_back(addr);
}
void HeatWhisperComponent::on_value(uint16_t addr, float v) {
  if (std::isnan(v)) {
    for (auto *s : sensors_) {
      if (s->get_register() == addr) {
        s->publish_state(NAN);
        if (!std::isnan(s->state)) s->internal_send_state_to_frontend(NAN);
      }
    }
    return;
  }
  const HwMeta *meta = meta_for(addr);
  float f = (meta != nullptr && meta->factor) ? (float) meta->factor : 1.0f;
  int32_t raw = (int32_t) std::lround(v * f);
  if (addr == 45001) last_alarm_raw_ = raw;
  writes_.record_known(addr, raw);
  {
    HW_STATE_LOCK();
    write_status_.confirmed(addr, raw);
  }
  observe_safeguard_(addr, raw, millis());
  publish_write_diagnostics_();
  for (auto *s : sensors_) {
    if (s->get_register() == addr) {
      bool was_unavailable = std::isnan(s->state);
      s->publish_state(v);
      if (was_unavailable && std::isnan(s->state)) s->internal_send_state_to_frontend(v);
    }
  }
  for (auto *n : numbers_)
    if (n->get_register() == addr) n->publish_state(v);
  for (auto *sw : switches_)
    if (sw->get_register() == addr) sw->publish_state(v != 0);
  for (auto *sel : selects_)
    if (sel->get_register() == addr) sel->publish_raw(raw);
}
void HeatWhisperComponent::record_bus_success_() {
  HW_STATE_LOCK();
  bus_health_.record_success(millis());
  bus_fresh_ = true;
}
bool HeatWhisperComponent::bus_healthy() const {
  HW_STATE_LOCK();
  return bus_health_.healthy(millis(), kNibeStaleMs);
}
uint32_t HeatWhisperComponent::bus_age_ms() const {
  HW_STATE_LOCK();
  return bus_health_.age_ms(millis());
}
const char *HeatWhisperComponent::write_status_to_text_(WriteStatus st) {
  switch (st) {
    case WriteStatus::NONE: return "none";
    case WriteStatus::PENDING: return "pending";
    case WriteStatus::SENT: return "sent";
    case WriteStatus::ACCEPTED: return "accepted";
    case WriteStatus::CONFIRMED: return "confirmed";
    case WriteStatus::FAILED: return "failed";
  }
  return "none";
}
const char *HeatWhisperComponent::write_status_text() const {
  WriteStatus st = WriteStatus::NONE;
  {
    HW_STATE_LOCK();
    st = write_status_.status();
  }
  return write_status_to_text_(st);
}
uint16_t HeatWhisperComponent::last_write_addr() const {
  HW_STATE_LOCK();
  return write_status_.addr();
}
void HeatWhisperComponent::publish_write_diagnostics_(bool force) {
  WriteStatus st = WriteStatus::NONE;
  uint16_t addr = 0;
  {
    HW_STATE_LOCK();
    st = write_status_.status();
    addr = write_status_.addr();
  }
  if (!force && write_diagnostics_published_ && st == published_write_status_ && addr == published_write_addr_) {
    return;
  }
  bool first = !write_diagnostics_published_;
  if (last_write_register_sensor_ != nullptr && (force || first || addr != published_write_addr_)) {
    last_write_register_sensor_->publish_state((float) addr);
  }
  if (last_write_status_sensor_ != nullptr && (force || first || st != published_write_status_)) {
    last_write_status_sensor_->publish_state(write_status_to_text_(st));
  }
  published_write_status_ = st;
  published_write_addr_ = addr;
  write_diagnostics_published_ = true;
}
void HeatWhisperComponent::arm_ota_alarm_reset() {
  HeatWhisperOtaAlarm flag{};
  flag.version = 1;
  flag.pending = 1;
  ESPPreferenceObject pref = global_preferences->make_preference<HeatWhisperOtaAlarm>(HW_OTA_ALARM_TYPE, true);
  pref.save(&flag);
  sync_preferences_();
}
void HeatWhisperComponent::schedule_ota_reboot() {
  if (is_loop_thread_()) {
    arm_ota_alarm_reset();
  }
  ota_reboot_pending_.store(true);
#ifdef HW_USE_THREAD_DISPATCH
  App.wake_loop_threadsafe();
#endif
}
void HeatWhisperComponent::load_ota_alarm_flag_() {
  ota_alarm_reset_pending_ = false;
  HeatWhisperOtaAlarm flag{};
  ESPPreferenceObject pref = global_preferences->make_preference<HeatWhisperOtaAlarm>(HW_OTA_ALARM_TYPE, true);
  if (!pref.load(&flag) || flag.version != 1) return;
  ota_alarm_reset_pending_ = flag.pending != 0;
}
bool HeatWhisperComponent::consume_ota_alarm_flag_() {
  bool was = ota_alarm_reset_pending_;
  ota_alarm_reset_pending_ = false;
  HeatWhisperOtaAlarm flag{};
  flag.version = 1;
  ESPPreferenceObject pref = global_preferences->make_preference<HeatWhisperOtaAlarm>(HW_OTA_ALARM_TYPE, true);
  pref.save(&flag);
  sync_preferences_();
  return was;
}
// One-shot: after an OTA the pump may latch 251 while we were offline.
// Clear only when the live alarm reads exactly 251; any other value
// consumes the flag and leaves the alarm for the user.
void HeatWhisperComponent::maybe_reset_ota_alarm_() {
  if (!ota_alarm_reset_pending_ || last_alarm_raw_ < 0) return;
  int32_t alarm = last_alarm_raw_;
  consume_ota_alarm_flag_();
  if (alarm != kModbusCommAlarm) return;
  if (request_alarm_reset()) {
    ESP_LOGW("heatwhisper", "Clearing expected Modbus comm alarm (251) after firmware update");
  }
}
#ifdef USE_OTA_STATE_LISTENER
void HeatWhisperComponent::on_ota_global_state(esphome::ota::OTAState state, float /*progress*/,
                                               uint8_t /*error*/,
                                               esphome::ota::OTAComponent * /*component*/) {
  if (state == esphome::ota::OTA_COMPLETED) {
    arm_ota_alarm_reset();
  }
}
#endif
}  // namespace heatwhisper
}  // namespace esphome
