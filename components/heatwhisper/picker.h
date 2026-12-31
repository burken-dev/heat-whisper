// components/heatwhisper/picker.h — runtime register picker web UI (Task 4).
#pragma once
#include "esphome/core/defines.h"
#if defined(USE_NETWORK) && !defined(USE_ZEPHYR)
#include "esphome/components/web_server_base/web_server_base.h"
#include "esphome/core/component.h"
#if (defined(USE_ESP32) && defined(USE_OTA)) || defined(HW_TEST_OTA_BACKEND)
#define HW_HAS_WEB_OTA 1
#include "esphome/components/ota/ota_backend_factory.h"
#include <mutex>
#endif
#include <cstddef>
#include <memory>
#include <string>
namespace esphome {
namespace heatwhisper {
class HeatWhisperComponent;
struct PickerCommand;
class HeatWhisperPickerHandler final : public AsyncWebHandler, public Component {
 public:
  HeatWhisperPickerHandler(web_server_base::WebServerBase *base, HeatWhisperComponent *parent)
      : base_(base), parent_(parent) {}
  bool canHandle(AsyncWebServerRequest *request) const override;
  bool isRequestHandlerTrivial() const override { return false; }
  void handleBody(AsyncWebServerRequest *request, uint8_t *data, size_t len, size_t index, size_t total) override;
  void handleRequest(AsyncWebServerRequest *request) override;
  void loop() override;
  void setup() override {
    this->base_->init();
    this->base_->add_handler(this);  // auth inherited, never add_handler_without_auth
  }
  float get_setup_priority() const override { return esphome::setup_priority::AFTER_WIFI; }
 protected:
  struct ListJsonCursor;
  bool check_csrf_(AsyncWebServerRequest *request) const;
  std::string list_json_() const;
  void send_list_json_(AsyncWebServerRequest *request) const;
  void send_picker_html_(AsyncWebServerRequest *request) const;
  void handle_save_(AsyncWebServerRequest *request);
  void handle_mode_save_(AsyncWebServerRequest *request);
  void handle_safeguards_save_(AsyncWebServerRequest *request);
  void handle_safeguard_reset_(AsyncWebServerRequest *request);
  void handle_control_enable_(AsyncWebServerRequest *request);
  void handle_control_disable_(AsyncWebServerRequest *request);
  bool require_post_access_(AsyncWebServerRequest *request, bool check_claimed = true) const;
  void dispatch_cmd_(AsyncWebServerRequest *request, std::shared_ptr<PickerCommand> cmd) const;
#ifdef HW_HAS_WEB_OTA
  void reset_ota_session_(bool abort_backend = true);
  void handle_ota_upload_response_(AsyncWebServerRequest *request);
  std::mutex ota_mu_;
  ota::OTABackendPtr ota_backend_;
  AsyncWebServerRequest *ota_request_{nullptr};
  size_t ota_written_{0};
  size_t ota_total_{0};
  uint32_t ota_last_chunk_ms_{0};
  int ota_status_code_{0};
  bool ota_done_{false};
  std::string ota_error_;
#endif
  web_server_base::WebServerBase *base_;
  HeatWhisperComponent *parent_;
};
}  // namespace heatwhisper
}  // namespace esphome
#endif  // USE_NETWORK && !USE_ZEPHYR
