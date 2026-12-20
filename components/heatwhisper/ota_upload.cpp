// components/heatwhisper/ota_upload.cpp — HA-gated firmware upload handler & auto-lock/reboot hooks
#include "heatwhisper.h"
#include "picker.h"
#include "esphome/core/application.h"
#include "esphome/core/hal.h"
#include <cstdio>

namespace esphome {
namespace heatwhisper {

bool HeatWhisperComponent::ota_upload_supported() const {
#ifdef HW_HAS_WEB_OTA
  return security_profile_ == SecurityProfile::UNIVERSAL;
#else
  return false;
#endif
}

void HeatWhisperComponent::set_ota_upload_unlocked(bool unlocked) {
  if (!ota_upload_supported()) {
    unlocked = false;
  }
  if (unlocked && !api_provisioned()) {
    ESP_LOGW("heatwhisper", "Refusing firmware upload unlock while UNCLAIMED");
    unlocked = false;
  }
  ota_upload_unlocked_.store(unlocked);
  if (unlocked) {
    ota_unlock_ms_ = millis();
    ESP_LOGW("heatwhisper", "Firmware upload unlocked for 5 minutes via Home Assistant");
  }
  if (ota_unlock_switch_ != nullptr) {
    ota_unlock_switch_->publish_state(unlocked);
  }
}

void HeatWhisperOtaUnlockSwitch::write_state(bool state) {
  if (parent_ != nullptr) parent_->set_ota_upload_unlocked(state);
}

bool HeatWhisperComponent::tick_ota_upload_(uint32_t now_ms) {
  if (ota_relock_pending_.exchange(false)) {
    if (ota_upload_unlocked_.load()) {
      set_ota_upload_unlocked(false);
      ESP_LOGW("heatwhisper", "Firmware upload switch auto-locked after upload");
    }
  }
  if (ota_upload_unlocked_.load() &&
      (!api_provisioned() || (now_ms - ota_unlock_ms_) >= kOtaUploadUnlockTimeoutMs)) {
    set_ota_upload_unlocked(false);
    ESP_LOGW("heatwhisper", "Firmware upload auto-locked");
  }
  if (ota_reboot_pending_.exchange(false) && !ota_reboot_armed_) {
    arm_ota_alarm_reset();
    ota_reboot_armed_ = true;
    ota_reboot_arm_ms_ = now_ms;
    ESP_LOGW("heatwhisper", "Firmware uploaded; rebooting in %ums", (unsigned) kOtaRebootDelayMs);
  }
  if (ota_reboot_armed_ && (now_ms - ota_reboot_arm_ms_) >= kOtaRebootDelayMs) {
    ota_reboot_armed_ = false;
    App.safe_reboot();
    return true;
  }
  return false;
}

#if defined(USE_NETWORK) && !defined(USE_ZEPHYR)
#ifdef HW_HAS_WEB_OTA
void HeatWhisperPickerHandler::reset_ota_session_(bool abort_backend) {
  if (abort_backend && this->ota_backend_) {
    this->ota_backend_->abort();
  }
  this->ota_backend_.reset();
  this->ota_request_ = nullptr;
  this->ota_written_ = 0;
  this->ota_total_ = 0;
  this->ota_status_code_ = 0;
  this->ota_done_ = false;
  this->ota_error_.clear();
}
#endif

void HeatWhisperPickerHandler::handleBody(AsyncWebServerRequest *request, uint8_t *data, size_t len, size_t index,
                                          size_t total) {
#ifdef HW_HAS_WEB_OTA
#ifdef USE_ESP32
  char url_buf[AsyncWebServerRequest::URL_BUF_SIZE];
  StringRef url = request->url_to(url_buf);
#else
  const auto &url = request->url();
#endif
  if (request->method() != HTTP_POST || url != ESPHOME_F("/heatwhisper/ota/upload")) return;
  std::lock_guard<std::mutex> lock(this->ota_mu_);
  if (index == 0) {
    if (this->ota_request_ != nullptr && this->ota_request_ != request) {
      return;
    }
    if (!this->check_csrf_(request)) {
      return;
    }
    this->reset_ota_session_(false);
    this->ota_request_ = request;
    this->ota_total_ = total;
    this->ota_last_chunk_ms_ = millis();
    if (!this->parent_->ota_upload_supported()) {
      this->ota_status_code_ = 404;
      this->ota_error_ = "web firmware upload is disabled in this profile";
      return;
    }
    if (!this->parent_->api_provisioned()) {
      this->ota_status_code_ = 403;
      this->ota_error_ = "unclaimed device: add HeatWhisper in Home Assistant first";
      return;
    }
    if (!this->parent_->ota_upload_unlocked()) {
      this->ota_status_code_ = 403;
      this->ota_error_ = "firmware upload locked: turn ON Unlock Firmware Upload in Home Assistant";
      return;
    }
    if (total == 0) {
      this->ota_status_code_ = 400;
      this->ota_error_ = "empty firmware image";
      return;
    }
    this->ota_backend_ = ota::make_ota_backend();
    auto res = this->ota_backend_ ? this->ota_backend_->begin(total) : ota::OTA_RESPONSE_ERROR_MAGIC;
    if (res != ota::OTA_RESPONSE_OK) {
      if (this->ota_backend_) {
        this->ota_backend_->abort();
        this->ota_backend_.reset();
      }
      char err_buf[48];
      snprintf(err_buf, sizeof(err_buf), "OTA begin failed (0x%02X)", (unsigned) res);
      this->ota_status_code_ = 400;
      this->ota_error_ = err_buf;
      this->parent_->request_ota_relock();
      return;
    }
  }
  if (request != this->ota_request_) return;
  if (this->ota_status_code_ != 0 && !this->ota_error_.empty()) return;
  if (!this->parent_->ota_upload_unlocked()) {
    if (this->ota_backend_) {
      this->ota_backend_->abort();
      this->ota_backend_.reset();
    }
    this->ota_status_code_ = 403;
    this->ota_error_ = "firmware upload aborted: upload switch locked";
    return;
  }
  if (!this->ota_backend_) {
    this->ota_status_code_ = 400;
    this->ota_error_ = "missing OTA session (start at offset 0)";
    return;
  }
  if (index != this->ota_written_ || len == 0 || data == nullptr || index + len > this->ota_total_) {
    this->ota_backend_->abort();
    this->ota_backend_.reset();
    this->ota_status_code_ = 400;
    this->ota_error_ = "invalid firmware stream offset/size";
    this->parent_->request_ota_relock();
    return;
  }
  auto wres = this->ota_backend_->write(data, len);
  if (wres != ota::OTA_RESPONSE_OK) {
    this->ota_backend_->abort();
    this->ota_backend_.reset();
    char err_buf[48];
    snprintf(err_buf, sizeof(err_buf), "OTA write failed (0x%02X)", (unsigned) wres);
    this->ota_status_code_ = 400;
    this->ota_error_ = err_buf;
    this->parent_->request_ota_relock();
    return;
  }
  this->ota_written_ += len;
  this->ota_last_chunk_ms_ = millis();
  if (this->ota_written_ == this->ota_total_) {
    auto eres = this->ota_backend_->end();
    this->ota_backend_.reset();
    if (eres != ota::OTA_RESPONSE_OK) {
      char err_buf[48];
      snprintf(err_buf, sizeof(err_buf), "OTA end failed (0x%02X)", (unsigned) eres);
      this->ota_status_code_ = 400;
      this->ota_error_ = err_buf;
      this->parent_->request_ota_relock();
      return;
    }
    this->ota_status_code_ = 200;
    this->ota_done_ = true;
    this->parent_->request_ota_relock();
    this->parent_->schedule_ota_reboot();
  }
#else
  (void) request; (void) data; (void) len; (void) index; (void) total;
#endif
}

#ifdef HW_HAS_WEB_OTA
void HeatWhisperPickerHandler::handle_ota_upload_response_(AsyncWebServerRequest *request) {
  std::lock_guard<std::mutex> lock(this->ota_mu_);
  if (!this->check_csrf_(request)) {
    if (this->ota_request_ == request) {
      this->reset_ota_session_();
    }
    request->send(403, "text/plain", "forbidden: missing or invalid CSRF header");
    return;
  }
  if (this->ota_request_ != nullptr && this->ota_request_ != request) {
    request->send(409, "text/plain", "firmware upload already in progress");
    return;
  }
  if (!this->parent_->ota_upload_supported()) {
    if (this->ota_request_ == request) {
      this->reset_ota_session_(false);
    }
    request->send(404, "text/plain", "web firmware upload is disabled in this profile");
    return;
  }
  if (this->ota_request_ == nullptr) {
    if (!this->parent_->api_provisioned()) {
      request->send(403, "text/plain", "unclaimed device: add HeatWhisper in Home Assistant first");
      return;
    }
    if (!this->parent_->ota_upload_unlocked()) {
      request->send(403, "text/plain", "firmware upload locked: turn ON Unlock Firmware Upload in Home Assistant");
      return;
    }
    request->send(400, "text/plain", "empty firmware image");
    return;
  }
  int code = this->ota_status_code_;
  std::string msg = this->ota_error_;
  bool done = this->ota_done_;
  if (this->ota_backend_) {
    if (code == 0) {
      code = 400;
      msg = "incomplete firmware upload";
    }
    this->parent_->request_ota_relock();
  }
  this->reset_ota_session_();
  if (done && code == 200) {
    request->send(200, "text/plain", "firmware upload complete; rebooting");
    return;
  }
  request->send(code != 0 ? code : 400, "text/plain",
                msg.empty() ? "firmware upload failed" : msg.c_str());
}
#endif

void HeatWhisperPickerHandler::loop() {
#ifdef HW_HAS_WEB_OTA
  std::lock_guard<std::mutex> lock(this->ota_mu_);
  if (!this->ota_backend_) return;
  uint32_t now = millis();
  if (!this->parent_->ota_upload_unlocked()) {
    ESP_LOGW("heatwhisper", "Aborting firmware upload: unlock switch turned OFF");
    this->ota_backend_->abort();
    this->ota_backend_.reset();
    this->ota_status_code_ = 403;
    this->ota_error_ = "firmware upload aborted: upload switch locked";
    return;
  }
  if ((now - this->ota_last_chunk_ms_) >= kOtaUploadStallTimeoutMs) {
    ESP_LOGW("heatwhisper", "Aborting stalled firmware upload after %ums", (unsigned) kOtaUploadStallTimeoutMs);
    this->reset_ota_session_();
    this->parent_->request_ota_relock();
  }
#endif
}
#endif  // USE_NETWORK && !USE_ZEPHYR

}  // namespace heatwhisper
}  // namespace esphome
