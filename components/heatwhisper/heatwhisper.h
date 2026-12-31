// components/heatwhisper/heatwhisper.h
#pragma once
#include "esphome/core/component.h"
#include "esphome/core/defines.h"
#include "esphome/core/log.h"
#include "esphome/components/uart/uart.h"
#include "esphome/components/sensor/sensor.h"
#include "esphome/components/text_sensor/text_sensor.h"
#include "esphome/components/number/number.h"
#include "esphome/components/select/select.h"
#include "esphome/components/switch/switch.h"
#include "esphome/components/button/button.h"
#include "esphome/core/preferences.h"
#include "esphome/core/application.h"
#ifdef USE_OTA_STATE_LISTENER
#include "esphome/components/ota/ota_backend.h"
#endif
#include "catalog.h"
#include "bus_health.h"
#include "control_grant.h"
#include "nibe.h"
#include "safety.h"
#include "safeguard.h"
#include "write_queue.h"
#include "write_status.h"
#include <atomic>
#include <deque>
#include <memory>
#include <string>
#include <utility>
#include <vector>
#if defined(USE_ESP32) || defined(HW_TEST_THREADS)
#define HW_USE_THREAD_DISPATCH 1
#include <chrono>
#include <condition_variable>
#include <mutex>
#ifdef USE_ESP32
#include <freertos/FreeRTOS.h>
#include <freertos/task.h>
#else
#include <thread>
#endif
#endif
// Firmware identity baked by codegen (git describe); "dev" when unknown.
#ifndef HW_FW_VERSION
#define HW_FW_VERSION "dev"
#endif
// ponytail: must match SIZE_CODES in registers.py
namespace esphome {
namespace heatwhisper {
enum HwSize : uint8_t { HW_U8 = 0, HW_S8, HW_U16, HW_S16, HW_U32, HW_S32 };
class HeatWhisperComponent;  // entities hold a parent pointer only
class HeatWhisperSensor : public esphome::sensor::Sensor, public esphome::Component {
 public:
  void set_register(uint16_t a) { addr_ = a; }
  uint16_t get_register() const { return addr_; }
 protected:
  uint16_t addr_{0};
};
class HeatWhisperNumber : public esphome::number::Number, public esphome::Component {
 public:
  void set_parent(HeatWhisperComponent *p) { parent_ = p; }
  void set_register(uint16_t a) { addr_ = a; }
  uint16_t get_register() const { return addr_; }
  void control(float value) override;  // clamp to active-model range, queue_write
 protected:
  HeatWhisperComponent *parent_{nullptr};
  uint16_t addr_{0};
};
class HeatWhisperSelect : public esphome::select::Select, public esphome::Component {
 public:
  void set_parent(HeatWhisperComponent *p) { parent_ = p; }
  void set_register(uint16_t a) { addr_ = a; }
  uint16_t get_register() const { return addr_; }
  void set_mapping(const std::vector<int32_t> &raws) { raws_ = raws; }
  void set_labels(const std::vector<std::string> &labels);  // owns strings, publishes traits options
  void publish_raw(int32_t raw);  // raw->index fan-out; unknown raws skipped
  void control(const std::string &value) override;
 protected:
  HeatWhisperComponent *parent_{nullptr};
  uint16_t addr_{0};
  std::vector<int32_t> raws_;
  std::vector<std::string> labels_;  // owns option strings; traits hold pointers into these
};
class HeatWhisperSwitch : public esphome::switch_::Switch, public esphome::Component {
 public:
  void set_parent(HeatWhisperComponent *p) { parent_ = p; }
  void set_register(uint16_t a) { addr_ = a; }
  uint16_t get_register() const { return addr_; }
  void write_state(bool state) override;
 protected:
  HeatWhisperComponent *parent_{nullptr};
  uint16_t addr_{0};
};
class HeatWhisperAlarmResetButton : public esphome::button::Button {
  public:
    void set_parent(HeatWhisperComponent *p) { parent_ = p; }
  protected:
    void press_action() override;
    HeatWhisperComponent *parent_{nullptr};
};
class HeatWhisperSafeguardResetButton : public esphome::button::Button {
  public:
    void set_parent(HeatWhisperComponent *p) { parent_ = p; }
    void set_register(uint16_t addr) { addr_ = addr; }
  protected:
    void press_action() override;
    HeatWhisperComponent *parent_{nullptr};
    uint16_t addr_{0};
};
class HeatWhisperPickerUnlockSwitch : public esphome::switch_::Switch {
  public:
    void set_parent(HeatWhisperComponent *p) { parent_ = p; }
  protected:
    void write_state(bool state) override;
    HeatWhisperComponent *parent_{nullptr};
};
class HeatWhisperOtaUnlockSwitch : public esphome::switch_::Switch {
  public:
    void set_parent(HeatWhisperComponent *p) { parent_ = p; }
  protected:
    void write_state(bool state) override;
    HeatWhisperComponent *parent_{nullptr};
};
// HeatWhisperSelection + HeatWhisperSelectionV1 live in safety.h (with per-slot ro_mask).
// Runtime Modbus override: YAML stays default nibe; picker saves {mode,model}
// to flash, reboot applies it. mode 0=nibe, 1=modbus. The 24-byte model field
// covers every compiled NIBE model name with room to spare.
struct HeatWhisperMode {
  uint32_t version{1};
  uint8_t mode{0};
  char model[24]{};
};
static_assert(sizeof(HeatWhisperMode{}) == 32, "HeatWhisperMode layout");

// NIBE-bus slave address: we emulate a MODBUS40 accessory (fixed 0x20).
inline constexpr uint8_t kModbus40Addr = 0x20;
inline constexpr uint32_t kNibeStaleMs = 120000;
inline constexpr uint32_t kWriteConfirmTimeoutMs = 60000;
inline constexpr uint32_t kPickerUnlockTimeoutMs = 900000;
inline constexpr uint32_t kOtaUploadUnlockTimeoutMs = 300000;
inline constexpr uint32_t kOtaUploadStallTimeoutMs = 15000;
inline constexpr uint32_t kOtaRebootDelayMs = 500;
inline constexpr uint32_t kModelDetectRebootDelayMs = 2000;
inline constexpr uint32_t HW_SEL_TYPE = 0x6E696273UL;       // v1 legacy (108B): read fallback for OTA migration
inline constexpr uint32_t HW_SEL_V2_TYPE = 0x6E696274UL;    // v2 (116B): includes per-slot ro_mask
inline constexpr uint32_t HW_GRANT_TYPE = 0x68776367UL;     // "hwcg": control grant only, never mode
inline constexpr uint32_t HW_MODE_TYPE = 0x68776D6FUL;      // keep: runtime mode survives OTA
inline constexpr uint32_t HW_OTA_ALARM_TYPE = 0x68776F41UL; // "hwoA": OTA-caused alarm-251 reset, one-shot
inline constexpr uint32_t HW_SAFEGUARD_TYPE = 0x68777367UL; // "hwsg": persisted safeguard config + latches
inline constexpr int32_t kModbusCommAlarm = 251;            // 45001 raw: MODBUS40 comm loss
struct HeatWhisperOtaAlarm {
  uint32_t version{1};
  uint8_t pending{0};
  uint8_t reserved[3]{};
};
static_assert(sizeof(HeatWhisperOtaAlarm{}) == 8, "OTA alarm flag layout");
#ifdef HW_USE_THREAD_DISPATCH
#define HW_STATE_LOCK() std::lock_guard<std::mutex> hw_state_lock_(this->state_mu_)
#else
#define HW_STATE_LOCK() ((void) 0)
#endif
#ifdef HW_USE_THREAD_DISPATCH
#define HW_SAFEGUARD_SAVE_LOCK() std::lock_guard<std::mutex> hw_safeguard_save_lock_(this->safeguard_save_mu_)
#define HW_SAFEGUARD_PUBLISH_LOCK() std::lock_guard<std::mutex> hw_safeguard_publish_lock_(this->safeguard_publish_mu_)
#else
#define HW_SAFEGUARD_SAVE_LOCK() ((void) 0)
#define HW_SAFEGUARD_PUBLISH_LOCK() ((void) 0)
#endif
const char *base_name_for(uint16_t addr);
static_assert(kMaxSelectionSlots == HW_MAX_SELECTION, "selection slots match catalog cap");
// Active runtime safeguard: persisted config joined with the single-register
// timer. Copied into PickerSnapshot (fixed arrays) so the web thread never
// holds a pointer into live loop state.
struct SafeguardRuntime {
  uint16_t addr;
  int32_t fallback_raw;
  uint32_t timeout_sec;
  SafeguardTimer timer;
  RestorePhase restore{RestorePhase::IDLE};
  uint32_t restore_sent_ms{0};
  uint32_t restore_retry_since_ms{0};
  bool restore_delayed{false};
  std::string published_status;
};
enum class SafeguardRecoveryResult : uint8_t {
  RESET,
  RETRY_QUEUED,
  NOT_LATCHED,
  BUSY,
  NOT_READY,
  UNAUTHORIZED,
  SAVE_FAILED,
};
// Safeguard view for the picker (Task 5): saved config plus active/latched
// state resolved from the runtime entries.
struct PickerSafeguardSnapshot {
  uint16_t addr{0};
  int32_t fallback_raw{0};
  uint32_t timeout_sec{0};
  uint32_t remaining_sec{0};
  SafeguardPhase phase{SafeguardPhase::UNINITIALIZED};
  RestorePhase restore{RestorePhase::IDLE};
  bool active{false};
  bool latched{false};
  bool reset_available{false};
  bool persist_failed{false};
};
struct PickerSnapshot {
  const HwModel *active_model{nullptr};
  bool model_known{false};
  bool model_reboot_required{false};
  bool modbus40_seen{false};
  bool experimental_models{false};
  bool model_empty{true};
  SecurityMode security_mode{SecurityMode::UNCLAIMED};
  bool picker_unlocked{false};
  bool control_pending_reboot{false};
  bool bus_healthy{false};
  WriteStatus write_status{WriteStatus::NONE};
  bool ota_upload_supported{false};
  bool ota_upload_unlocked{false};
  HeatWhisperSelection saved_sel{};
  bool has_saved_sel{false};
  PickerSafeguardSnapshot safeguards[kMaxSelectionSlots]{};
  uint16_t safeguard_count{0};
};

struct PickerCommand {
  enum Type : uint8_t {
    SAVE_SELECTION = 0,
    SAVE_MODE,
    ENABLE_CONTROL,
    DISABLE_CONTROL,
    RESET_ALARM,
    SAVE_SAFEGUARDS,
    RESET_SAFEGUARD,
  };
  Type type{SAVE_SELECTION};
  uint16_t addrs[HW_MAX_SELECTION]{};
  uint16_t count{0};
  uint64_t ro_mask{0};
  SafeguardConfig safeguards[kMaxSelectionSlots]{};
  uint16_t safeguard_count{0};
  uint16_t safeguard_addr{0};
  std::string mode;
  std::string model;
  uint8_t protocol{0};
  std::string firmware;
  std::string preset;
  bool done{false};
  int http_status{500};
  std::string http_body;
};

class HeatWhisperComponent : public esphome::Component,
                             public esphome::uart::UARTDevice
#ifdef USE_OTA_STATE_LISTENER
                             , public esphome::ota::OTAGlobalStateListener
#endif
{
  public:
#ifdef USE_OTA_STATE_LISTENER
  void on_ota_global_state(esphome::ota::OTAState state, float progress, uint8_t error,
                           esphome::ota::OTAComponent *component) override;
#endif
  // Run after APIServer::setup() (AFTER_WIFI) so runtime Noise PSK is loaded first.
  float get_setup_priority() const override { return esphome::setup_priority::AFTER_WIFI - 10.0f; }
  void set_model(const std::string &m) {
#ifdef HW_USE_THREAD_DISPATCH
    std::lock_guard<std::mutex> lk(state_mu_);
#endif
    model_ = m;
  }
  void set_flow_control_pin(esphome::GPIOPin *p) { flow_pin_ = p; }
  void set_last_write_register_sensor(esphome::sensor::Sensor *s) { last_write_register_sensor_ = s; }
  void set_last_write_status_sensor(esphome::text_sensor::TextSensor *s) { last_write_status_sensor_ = s; }
  void setup() override;
  void set_poll_registers(const std::vector<uint16_t> &addrs);
  void ensure_polled(uint16_t addr);
  QueueResult queue_write(uint16_t addr, int32_t raw, bool dedupe = true,
                          WriteSource source = WriteSource::EXTERNAL_WRITE) {
    bool reboot_req = false;
    {
#ifdef HW_USE_THREAD_DISPATCH
      std::lock_guard<std::mutex> lk(state_mu_);
#endif
      reboot_req = model_reboot_required_;
    }
    if (reboot_req) {
      if (source == WriteSource::EXTERNAL_WRITE) {
#ifdef HW_USE_THREAD_DISPATCH
        std::lock_guard<std::mutex> lk(state_mu_);
#endif
        write_status_.begin(addr, raw, dedupe);
        write_status_.failed();
      }
      publish_write_diagnostics_();
      ESP_LOGW("heatwhisper", "Dropping write addr %u: model changed, reboot required", addr);
      return QueueResult::DROPPED_UNAUTHORIZED;
    }
    if (!register_write_allowed(addr)) {
      if (source == WriteSource::EXTERNAL_WRITE) {
#ifdef HW_USE_THREAD_DISPATCH
        std::lock_guard<std::mutex> lk(state_mu_);
#endif
        write_status_.begin(addr, raw, dedupe);
        write_status_.failed();
      }
      publish_write_diagnostics_();
      ESP_LOGW("heatwhisper", "Dropping write addr %u: control/model/bus policy rejected it", addr);
      return QueueResult::DROPPED_UNAUTHORIZED;
    }
    if (source == WriteSource::EXTERNAL_WRITE && !safeguard_external_write_allowed(addr)) {
      {
#ifdef HW_USE_THREAD_DISPATCH
        std::lock_guard<std::mutex> lk(state_mu_);
#endif
        write_status_.begin(addr, raw, dedupe);
        write_status_.failed();
      }
      publish_write_diagnostics_();
      ESP_LOGD("heatwhisper", "Dropping protected external write addr %u (uninitialized/latched safeguard)", addr);
      return QueueResult::DROPPED_LATCHED;
    }
    auto res = writes_.enqueue(addr, raw, dedupe, false, source);
    if (res == QueueResult::ENQUEUED || res == QueueResult::COALESCED || res == QueueResult::EVICTED_OLDEST) {
#ifdef HW_USE_THREAD_DISPATCH
      std::lock_guard<std::mutex> lk(state_mu_);
#endif
      if (write_status_.status() != WriteStatus::SENT && write_status_.status() != WriteStatus::ACCEPTED) {
        write_status_.begin(addr, raw, dedupe);
      }
    }
    if (res == QueueResult::DROPPED_UNWRITABLE) {
      if (source == WriteSource::EXTERNAL_WRITE) {
#ifdef HW_USE_THREAD_DISPATCH
        std::lock_guard<std::mutex> lk(state_mu_);
#endif
        write_status_.begin(addr, raw, dedupe);
        write_status_.failed();
      }
      ESP_LOGW("heatwhisper", "Dropping sub-20000 write addr %u", addr);
    } else if (res == QueueResult::EVICTED_OLDEST) {
      ESP_LOGW("heatwhisper", "Write queue full, dropping oldest");
    } else if (res == QueueResult::SKIPPED_NOOP || res == QueueResult::SKIPPED_DUPE) {
      ESP_LOGD("heatwhisper", "Skipping no-op write addr %u (already %d)", addr, (int) raw);
    } else if (res == QueueResult::CANCELLED) {
      if (source == WriteSource::EXTERNAL_WRITE) {
#ifdef HW_USE_THREAD_DISPATCH
        std::lock_guard<std::mutex> lk(state_mu_);
#endif
        write_status_.begin(addr, raw, dedupe);
        write_status_.failed();
      }
      ESP_LOGD("heatwhisper", "Cancelled pending write addr %u (reverted to %d)", addr, (int) raw);
    } else if (res == QueueResult::COALESCED) {
      ESP_LOGD("heatwhisper", "Coalesced pending write addr %u -> %d", addr, (int) raw);
    } else if (res == QueueResult::DROPPED_FULL) {
      if (source == WriteSource::EXTERNAL_WRITE) {
#ifdef HW_USE_THREAD_DISPATCH
        std::lock_guard<std::mutex> lk(state_mu_);
#endif
        write_status_.begin(addr, raw, dedupe);
        write_status_.failed();
      }
      ESP_LOGW("heatwhisper", "Write queue full, dropping write addr %u", addr);
    }
    publish_write_diagnostics_();
    return res;
  }
  void add_sensor(HeatWhisperSensor *s) { sensors_.push_back(s); ensure_polled(s->get_register()); }
  void add_number(HeatWhisperNumber *n) { numbers_.push_back(n); ensure_polled(n->get_register()); }
  void add_select(HeatWhisperSelect *s) { selects_.push_back(s); ensure_polled(s->get_register()); }
  void add_switch(HeatWhisperSwitch *s) { switches_.push_back(s); ensure_polled(s->get_register()); }
  bool load_selection(HeatWhisperSelection *out);
  bool save_selection(const uint16_t *addrs, uint16_t n, uint64_t ro_mask = 0);
  bool load_mode(HeatWhisperMode *out);
  bool save_mode(uint8_t mode, const char *model);
  bool modbus40_seen() const {
#ifdef HW_USE_THREAD_DISPATCH
    std::lock_guard<std::mutex> lk(state_mu_);
#endif
    return modbus40_seen_;
  }
  void create_entities();
  // Active-model register lookup; falls back to read-only HW_FALLBACK_META.
  const HwMeta *meta_for(uint16_t addr) const;
  const HwModel *active_model() const {
#ifdef HW_USE_THREAD_DISPATCH
    std::lock_guard<std::mutex> lk(state_mu_);
#endif
    return active_model_;
  }
  bool model_known() const {
#ifdef HW_USE_THREAD_DISPATCH
    std::lock_guard<std::mutex> lk(state_mu_);
#endif
    return model_known_;
  }
  bool model_reboot_required() const {
#ifdef HW_USE_THREAD_DISPATCH
    std::lock_guard<std::mutex> lk(state_mu_);
#endif
    return model_reboot_required_;
  }
  void set_experimental_models(bool enabled) {
#ifdef HW_USE_THREAD_DISPATCH
    std::lock_guard<std::mutex> lk(state_mu_);
#endif
    experimental_models_ = enabled;
  }
  bool experimental_models() const {
#ifdef HW_USE_THREAD_DISPATCH
    std::lock_guard<std::mutex> lk(state_mu_);
#endif
    return experimental_models_;
  }
  bool model_is_stable() const {
#ifdef HW_USE_THREAD_DISPATCH
    std::lock_guard<std::mutex> lk(state_mu_);
#endif
    return active_model_ != nullptr && active_model_->stable != 0;
  }
  void set_security_profile(SecurityProfile profile) { security_profile_ = profile; }
  SecurityProfile security_profile() const { return security_profile_; }
  bool api_provisioned() const;
  void set_api_provisioned_for_test(bool provisioned) { api_provisioned_override_ = provisioned ? 1 : 0; }
  SecurityMode security_mode() const;
  const char *security_mode_text() const { return security_mode_to_text_(security_mode()); }
  bool control_enabled() const { return security_mode() == SecurityMode::CONTROL; }
  bool control_pending_reboot() const {
#ifdef HW_USE_THREAD_DISPATCH
    std::lock_guard<std::mutex> lk(state_mu_);
#endif
    return grant_present_ && grant_.pending_reboot != 0;
  }
  bool enable_control(const std::string &model, uint8_t protocol,
                      const std::string &firmware_confirmation, const std::string &preset = "");
  bool disable_control() { revoke_control_grant(); return true; }
  void factory_reset_pairing();
  bool picker_unlocked() const {
    if (!api_provisioned()) return false;
#ifdef HW_USE_THREAD_DISPATCH
    std::lock_guard<std::mutex> lk(state_mu_);
#endif
    return picker_unlocked_;
  }
  void set_picker_unlocked(bool unlocked);
  bool ota_upload_supported() const;
  bool ota_upload_unlocked() const {
    return ota_upload_supported() && ota_upload_unlocked_.load() && api_provisioned();
  }
  void set_ota_upload_unlocked(bool unlocked);
  void request_ota_relock() { ota_relock_pending_.store(true); }
  void arm_ota_alarm_reset();
  void schedule_ota_reboot();
  void invalidate_control_grant() const;
  void revoke_control_grant();
  bool register_write_allowed(uint16_t addr) const;
  bool request_alarm_reset();
  // Per-register safeguards: strict fallback validation, persisted config, and
  // the external-write latch gate (queue entry + pre-TX).
  bool safeguard_fallback_allowed(uint16_t addr, int32_t raw) const;
  bool save_safeguards(const SafeguardConfig *entries, uint16_t count);
  bool safeguard_external_write_allowed(uint16_t addr) const;
  SafeguardRecoveryResult safeguard_recovery_action(uint16_t addr);
  bool bus_healthy() const;
  bool bus_seen() const {
#ifdef HW_USE_THREAD_DISPATCH
    std::lock_guard<std::mutex> lk(state_mu_);
#endif
    return bus_health_.seen();
  }
  uint32_t bus_age_ms() const;
  const char *write_status_text() const;
  static const char *security_mode_to_text_(SecurityMode m);
  static const char *write_status_to_text_(WriteStatus st);
  uint16_t last_write_addr() const;
  virtual void on_value(uint16_t addr, float v);  // fans out to entities (Task 5)
  const std::string &get_model() const { return model_; }
  void snapshot_for_picker(PickerSnapshot *out) const;
  bool dispatch_picker_command(std::shared_ptr<PickerCommand> cmd);
  void loop() override;
 protected:
  static const HwMeta *meta_for_model_(const HwModel *am, uint16_t addr);
  void load_safeguards_();
  bool persist_safeguards_();
  bool persist_safeguard_latch_(uint16_t addr, bool latched);
  bool persist_safeguard_latch_locked_(uint16_t addr, bool latched);
  bool prune_safeguards_for_selection_();
  bool commit_safeguards_(const HeatWhisperSafeguards &candidate, uint16_t clear_addr = 0,
                          bool allow_removal = false);
  void tick_safeguards_(uint32_t now_ms);
  void observe_safeguard_(uint16_t addr, int32_t raw, uint32_t now_ms);
  QueueResult queue_safeguard_restore_(SafeguardRuntime &rt, uint32_t now_ms, bool automatic);
  void on_safeguard_restore_sent_(uint16_t addr, uint32_t now_ms);
  void on_safeguard_restore_failed_(uint16_t addr, uint32_t now_ms, bool transmitted);
  void publish_safeguard_diagnostics_();
  void sync_preferences_() const {
    if (global_preferences != nullptr) global_preferences->sync();
  }
  void drain_writes_failed_locked_();
  bool tick_ota_upload_(uint32_t now_ms);
  void refresh_saved_selection_();
  void capture_loop_thread_() {
#ifdef USE_ESP32
    loop_task_ = xTaskGetCurrentTaskHandle();
#elif defined(HW_TEST_THREADS)
    loop_thread_id_ = std::this_thread::get_id();
#endif
  }
  bool is_loop_thread_() const {
#ifdef USE_ESP32
    return loop_task_ == nullptr || xTaskGetCurrentTaskHandle() == loop_task_;
#elif defined(HW_TEST_THREADS)
    return loop_thread_id_ == std::thread::id{} || std::this_thread::get_id() == loop_thread_id_;
#else
    return true;
#endif
  }
  void process_pending_picker_command_();
  void execute_picker_command_(PickerCommand *cmd);
  SecurityMode compute_security_mode_no_nvs_locked_(bool provisioned, bool *out_invalidate = nullptr) const;
  bool activate_model_(const std::string &model);
  void load_grant_();
  void apply_runtime_mode_();
  void process_nibe_rx_();
  void on_frame_(const uint8_t *f, uint8_t n);
  void record_bus_success_();
  void tx_(const uint8_t *d, size_t len);
  void send_ack_() { uint8_t b = 0x06; tx_(&b, 1); }
  bool modbus40_seen_{false};  // set on first 0x69/0x6B poll to 0x20
  void push_priority_poll_(uint16_t addr);
  std::vector<uint16_t> polled_;
  size_t poll_idx_{0};
  std::deque<uint16_t> priority_polls_;
  esphome::GPIOPin *flow_pin_{nullptr};
  std::string model_;
  const HwModel *active_model_{nullptr};  // null -> meta_for uses HW_FALLBACK_META
  bool model_known_{false};
  bool model_reboot_required_{false};  // announcement changed after creation; fail closed
  BusHealth bus_health_;
  bool bus_fresh_{false};  // cleared after the fresh-to-stale state is published
  bool experimental_models_{false};
  SecurityProfile security_profile_{SecurityProfile::UNIVERSAL};
  int8_t api_provisioned_override_{-1};
  bool picker_unlocked_{false};
  uint32_t picker_unlock_ms_{0};
  HeatWhisperPickerUnlockSwitch *picker_unlock_switch_{nullptr};
  std::atomic<bool> ota_upload_unlocked_{false};
  uint32_t ota_unlock_ms_{0};
  HeatWhisperOtaUnlockSwitch *ota_unlock_switch_{nullptr};
  std::atomic<bool> ota_relock_pending_{false};
  std::atomic<bool> ota_reboot_pending_{false};
  bool ota_reboot_armed_{false};
  uint32_t ota_reboot_arm_ms_{0};
  void load_ota_alarm_flag_();
  bool consume_ota_alarm_flag_();
  void maybe_reset_ota_alarm_();
  void publish_write_diagnostics_(bool force = false);
  bool ota_alarm_reset_pending_{false};
  int32_t last_alarm_raw_{-1};
  bool pending_model_reboot_{false};
  uint32_t model_detected_ms_{0};
  mutable ControlGrant grant_{};
  mutable bool grant_present_{false};  // const security_mode() clears invalid grants lazily
  bool fallback_entities_{false};  // announcements update metadata until the model-specific reboot
  std::deque<uint8_t> rx_;
  WriteQueue writes_;
  WriteStatusTracker write_status_;
  esphome::sensor::Sensor *last_write_register_sensor_{nullptr};
  esphome::text_sensor::TextSensor *last_write_status_sensor_{nullptr};
  WriteStatus published_write_status_{WriteStatus::NONE};
  uint16_t published_write_addr_{0};
  bool write_diagnostics_published_{false};
  std::vector<HeatWhisperSensor *> sensors_;
  std::vector<HeatWhisperNumber *> numbers_;
  std::vector<HeatWhisperSelect *> selects_;
  std::vector<HeatWhisperSwitch *> switches_;
  HeatWhisperSelection saved_sel_{};
  bool has_saved_sel_{false};
  std::vector<SafeguardRuntime> safeguards_;
  std::vector<uint16_t> safeguard_blocked_;  // latched addrs whose config is now invalid: gate external writes, never authorize restore
  HeatWhisperSafeguards saved_safeguards_{};
  bool safeguard_persist_failed_{false};
  std::vector<std::pair<uint16_t, esphome::text_sensor::TextSensor *>> safeguard_status_sensors_;
  std::deque<std::string> safeguard_entity_names_;
#ifdef HW_USE_THREAD_DISPATCH
  mutable std::mutex state_mu_;
  std::mutex safeguard_save_mu_;
  std::mutex safeguard_publish_mu_;
  std::mutex cmd_mu_;
  std::condition_variable cmd_done_cv_;
  std::condition_variable cmd_busy_cv_;
  std::shared_ptr<PickerCommand> pending_cmd_;
  bool cmd_in_progress_{false};
#ifdef USE_ESP32
  TaskHandle_t loop_task_{nullptr};
#else
  std::thread::id loop_thread_id_{};
#endif
#endif
};
}  // namespace heatwhisper
}  // namespace esphome
