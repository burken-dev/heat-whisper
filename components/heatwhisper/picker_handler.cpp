// components/heatwhisper/picker_handler.cpp — thread-safe picker command bridge & HTTP handlers
#include "heatwhisper.h"
#include "picker.h"
#if defined(USE_NETWORK) && !defined(USE_ZEPHYR)
#include "picker_ui.h"
#endif
#include "esphome/core/hal.h"
#include <algorithm>
#include <cstdio>
#include <cstring>
namespace esphome {
namespace heatwhisper {
void HeatWhisperComponent::snapshot_for_picker(PickerSnapshot *out) const {
  if (out == nullptr) return;
  bool provisioned = api_provisioned();
  bool ota_sup = ota_upload_supported();
  bool ota_unlk = ota_upload_unlocked_.load();
  uint32_t now_ms = millis();
  HW_STATE_LOCK();
  out->active_model = active_model_;
  out->model_known = model_known_;
  out->model_reboot_required = model_reboot_required_;
  out->modbus40_seen = modbus40_seen_;
  out->experimental_models = experimental_models_;
  out->model_empty = model_.empty();
  out->security_mode = compute_security_mode_no_nvs_locked_(provisioned);
  out->picker_unlocked = picker_unlocked_ && provisioned;
  out->control_pending_reboot = grant_present_ && grant_.pending_reboot != 0;
  out->bus_healthy = bus_health_.healthy(now_ms, kNibeStaleMs);
  out->write_status = write_status_.status();
  out->ota_upload_supported = ota_sup;
  out->ota_upload_unlocked = ota_sup && ota_unlk && provisioned;
  out->has_saved_sel = has_saved_sel_;
  if (has_saved_sel_) out->saved_sel = saved_sel_;
  // Safeguard snapshot: persisted config joined with active runtime state.
  out->safeguard_count = 0;
  uint16_t n = saved_safeguards_.count;
  if (n > kMaxSelectionSlots) n = kMaxSelectionSlots;
  for (uint16_t i = 0; i < n && out->safeguard_count < kMaxSelectionSlots; i++) {
    PickerSafeguardSnapshot &s = out->safeguards[out->safeguard_count++];
    const SafeguardStoredEntry &e = saved_safeguards_.entries[i];
    s.addr = e.addr;
    s.fallback_raw = e.fallback_raw;
    s.timeout_sec = e.timeout_sec;
    const SafeguardRuntime *rt = nullptr;
    for (const auto &r : safeguards_) {
      if (r.addr == e.addr) {
        rt = &r;
        break;
      }
    }
    if (rt != nullptr && rt->fallback_raw == e.fallback_raw &&
        rt->timeout_sec == e.timeout_sec) {
      s.active = true;
      s.phase = rt->timer.phase();
      s.remaining_sec = rt->timer.remaining_seconds(now_ms);
      s.latched = rt->timer.latched();
      s.restore = rt->restore;
      s.reset_available = rt->timer.latched() && rt->timer.has_observation() &&
                          rt->timer.observed_raw() == rt->fallback_raw;
    } else {
      s.active = false;
      s.phase = e.latched ? SafeguardPhase::LATCHED : SafeguardPhase::UNINITIALIZED;
      s.latched = e.latched != 0;
      s.restore = RestorePhase::IDLE;
      s.reset_available = false;
    }
    s.persist_failed = safeguard_persist_failed_;
  }
}
static bool require_picker_cmd_access_(const HeatWhisperComponent *self, PickerCommand *cmd, bool check_claimed) {
  if (check_claimed && !self->api_provisioned()) {
    cmd->http_status = 403;
    cmd->http_body = "unclaimed device: add HeatWhisper in Home Assistant first";
    return false;
  }
  if (!self->picker_unlocked()) {
    cmd->http_status = 403;
    cmd->http_body = "picker locked: turn ON Unlock Register Picker in Home Assistant";
    return false;
  }
  return true;
}
void HeatWhisperComponent::execute_picker_command_(PickerCommand *cmd) {
  if (cmd == nullptr) return;
  if (cmd->type == PickerCommand::SAVE_SELECTION) {
    if (!require_picker_cmd_access_(this, cmd, true)) return;
    if (model_reboot_required()) {
      cmd->http_status = 409;
      cmd->http_body = "model changed: reboot required before saving selection";
      return;
    }
    if (!model_known()) {
      cmd->http_status = 409;
      cmd->http_body = "unknown model: selection locked; set protocol and model in YAML and flash";
      return;
    }
    bool force_ro = (security_mode() != SecurityMode::CONTROL);
    for (uint16_t k = 0; k < cmd->count; k++) {
      const HwMeta *meta = meta_for(cmd->addrs[k]);
      if (meta == nullptr || safety::effective_tier(cmd->addrs[k], meta->rw) == HW_TIER_RO) {
        cmd->ro_mask &= ~(uint64_t{1} << k);
      } else if (force_ro) {
        cmd->ro_mask |= (uint64_t{1} << k);
      }
    }
    if (!save_selection(cmd->addrs, cmd->count, cmd->ro_mask)) {
      cmd->http_status = 500;
      cmd->http_body = "save failed";
      return;
    }
    cmd->http_status = 200;
    cmd->http_body = "saved,reboot";
    return;
  }
  if (cmd->type == PickerCommand::SAVE_MODE) {
    if (!require_picker_cmd_access_(this, cmd, true)) return;
    if (!model_known()) {
      cmd->http_status = 409;
      cmd->http_body = "unknown model: mode change locked; set protocol and model in YAML and flash";
      return;
    }
    if (cmd->mode != "nibe") {
      cmd->http_status = 400;
      cmd->http_body = "only native NIBE mode is supported";
      return;
    }
    if (!cmd->model.empty()) {
      for (uint8_t i = 0; i < HW_MODELS_N; i++) {
        if (cmd->model == HW_MODELS[i].name && !HW_MODELS[i].stable && !experimental_models()) {
          cmd->http_status = 403;
          cmd->http_body = "experimental model requires experimental_models: true";
          return;
        }
      }
    }
    const char *m = cmd->model.empty() ? "" : cmd->model.c_str();
    if (!save_mode(0, m)) {
      cmd->http_status = 500;
      cmd->http_body = "save failed";
      return;
    }
    revoke_control_grant();
    set_model(cmd->model);
    cmd->http_status = 200;
    cmd->http_body = "saved,reboot";
    return;
  }
  if (cmd->type == PickerCommand::ENABLE_CONTROL) {
    if (!require_picker_cmd_access_(this, cmd, true)) return;
    if (!model_known()) {
      cmd->http_status = 409;
      cmd->http_body = "unknown model: control enable locked";
      return;
    }
    if (!cmd->preset.empty() && cmd->preset != "optimizer") {
      cmd->http_status = 400;
      cmd->http_body = "unknown preset (expected empty or 'optimizer')";
      return;
    }
    if (cmd->model.empty() || cmd->firmware.empty() || cmd->protocol != 0 ||
        !enable_control(cmd->model, cmd->protocol, cmd->firmware, cmd->preset)) {
      cmd->http_status = 400;
      cmd->http_body = "model, protocol=0, and exact firmware confirmation required";
      return;
    }
    cmd->http_status = 200;
    cmd->http_body = "saved,reboot";
    return;
  }
  if (cmd->type == PickerCommand::DISABLE_CONTROL) {
    if (!require_picker_cmd_access_(this, cmd, true)) return;
    disable_control();
    cmd->http_status = 200;
    cmd->http_body = "disabled,reboot";
    return;
  }
  if (cmd->type == PickerCommand::RESET_ALARM) {
    if (!require_picker_cmd_access_(this, cmd, false)) return;
    QueueResult res = QueueResult::DROPPED_UNAUTHORIZED;
    if (!request_alarm_reset(&res)) {
      if (res == QueueResult::DROPPED_UNAUTHORIZED || res == QueueResult::DROPPED_UNWRITABLE) {
        cmd->http_status = 403;
        cmd->http_body = "alarm reset requires active NIBE control and a healthy pump connection";
      } else if (res == QueueResult::DROPPED_FULL) {
        cmd->http_status = 409;
        cmd->http_body = "alarm reset rejected: write queue full (safeguard restoration pending)";
      } else {
        cmd->http_status = 409;
        cmd->http_body = "alarm reset rejected: write queue unavailable";
      }
      return;
    }
    cmd->http_status = 200;
    cmd->http_body = "alarm reset queued";
    return;
  }
  if (cmd->type == PickerCommand::SAVE_SAFEGUARDS) {
    if (!require_picker_cmd_access_(this, cmd, true)) return;
    if (cmd->safeguard_count == 0) {
      if (!save_safeguards(nullptr, 0)) {
        cmd->http_status = 500;
        cmd->http_body = "save failed";
        return;
      }
      cmd->http_status = 200;
      cmd->http_body = "saved";
      return;
    }
    if (model_reboot_required()) {
      cmd->http_status = 409;
      cmd->http_body = "model changed: reboot required before saving safeguards";
      return;
    }
    if (!model_known()) {
      cmd->http_status = 409;
      cmd->http_body = "unknown model: safeguards locked; set protocol and model in YAML and flash";
      return;
    }
    if (security_mode() != SecurityMode::CONTROL) {
      cmd->http_status = 403;
      cmd->http_body = "safeguards require active NIBE control";
      return;
    }
    HeatWhisperSelection sel{};
    bool has_sel = false;
    {
      HW_STATE_LOCK();
      has_sel = has_saved_sel_;
      sel = saved_sel_;
    }
    for (uint16_t i = 0; i < cmd->safeguard_count; i++) {
      const SafeguardConfig &e = cmd->safeguards[i];
      if (!safeguard_fallback_allowed(e.addr, e.fallback_raw)) {
        cmd->http_status = 400;
        cmd->http_body = "invalid fallback value for register " + std::to_string(e.addr);
        return;
      }
      bool selected_writable = false;
      if (has_sel) {
        for (uint16_t k = 0; k < sel.count && k < kMaxSelectionSlots; k++) {
          if (sel.addrs[k] == e.addr && !sel.is_ro(k)) {
            selected_writable = true;
            break;
          }
        }
      }
      if (!selected_writable) {
        cmd->http_status = 400;
        cmd->http_body = "register " + std::to_string(e.addr) +
                         " is not selected as writable";
        return;
      }
    }
    if (!save_safeguards(cmd->safeguards, cmd->safeguard_count)) {
      cmd->http_status = 500;
      cmd->http_body = "save failed";
      return;
    }
    cmd->http_status = 200;
    cmd->http_body = "saved";
    return;
  }
  if (cmd->type == PickerCommand::RESET_SAFEGUARD) {
    if (!require_picker_cmd_access_(this, cmd, true)) return;
    switch (safeguard_recovery_action(cmd->safeguard_addr)) {
      case SafeguardRecoveryResult::RESET:
        cmd->http_status = 200;
        cmd->http_body = "reset";
        return;
      case SafeguardRecoveryResult::RETRY_QUEUED:
        cmd->http_status = 200;
        cmd->http_body = "retry queued";
        return;
      case SafeguardRecoveryResult::NOT_LATCHED:
        cmd->http_status = 409;
        cmd->http_body = "not latched: no safeguard recovery pending";
        return;
      case SafeguardRecoveryResult::BUSY:
        cmd->http_status = 409;
        cmd->http_body = "busy: safeguard restoration already pending";
        return;
      case SafeguardRecoveryResult::NOT_READY:
        cmd->http_status = 409;
        cmd->http_body = "not ready: safeguard recovery unavailable";
        return;
      case SafeguardRecoveryResult::UNAUTHORIZED:
        cmd->http_status = 403;
        cmd->http_body = "unauthorized: control, model, selection, or bus policy denied recovery";
        return;
      case SafeguardRecoveryResult::SAVE_FAILED:
        cmd->http_status = 500;
        cmd->http_body = "save failed";
        return;
    }
    cmd->http_status = 500;
    cmd->http_body = "save failed";
    return;
  }
}
bool HeatWhisperComponent::dispatch_picker_command(std::shared_ptr<PickerCommand> cmd) {
  if (!cmd) return false;
  if (is_loop_thread_()) {
    execute_picker_command_(cmd.get());
    cmd->done = true;
    return true;
  }
#ifdef HW_USE_THREAD_DISPATCH
  std::unique_lock<std::mutex> lk(cmd_mu_);
  if (!cmd_busy_cv_.wait_for(lk, std::chrono::milliseconds(2000),
                             [this]() { return !pending_cmd_ && !cmd_in_progress_; })) {
    return false;
  }
  pending_cmd_ = cmd;
  lk.unlock();
  App.wake_loop_threadsafe();
  lk.lock();
  if (!cmd_done_cv_.wait_for(lk, std::chrono::milliseconds(2000),
                             [&cmd]() { return cmd->done; })) {
    if (pending_cmd_ == cmd) {
      pending_cmd_.reset();
      cmd_busy_cv_.notify_one();
    }
    return false;
  }
  return true;
#else
  execute_picker_command_(cmd.get());
  cmd->done = true;
  return true;
#endif
}
void HeatWhisperComponent::process_pending_picker_command_() {
#ifdef HW_USE_THREAD_DISPATCH
  std::shared_ptr<PickerCommand> cmd;
  {
    std::lock_guard<std::mutex> lk(cmd_mu_);
    if (!pending_cmd_) return;
    cmd = std::move(pending_cmd_);
    cmd_in_progress_ = true;
  }
  execute_picker_command_(cmd.get());
  {
    std::lock_guard<std::mutex> lk(cmd_mu_);
    cmd->done = true;
    cmd_in_progress_ = false;
  }
  cmd_done_cv_.notify_all();
  cmd_busy_cv_.notify_one();
#endif
}
#if defined(USE_NETWORK) && !defined(USE_ZEPHYR)
static std::string request_url_(AsyncWebServerRequest *request) {
#ifdef USE_ESP32
  char url_buf[AsyncWebServerRequest::URL_BUF_SIZE];
  return request->url_to(url_buf).str();
#else
  return request->url().c_str();
#endif
}
static std::string request_arg_(AsyncWebServerRequest *request, const char *name) {
  return request->hasArg(name) ? request->arg(name).c_str() : std::string();
}
bool HeatWhisperPickerHandler::canHandle(AsyncWebServerRequest *request) const {
  std::string url = request_url_(request);
  auto m = request->method();
  if (m == HTTP_GET) return url == "/" || url == "/heatwhisper/registers";
  if (m != HTTP_POST) return false;
  return url == "/heatwhisper/registers/save" || url == "/heatwhisper/registers/mode" ||
         url == "/heatwhisper/control/enable" || url == "/heatwhisper/control/disable" ||
         url == "/heatwhisper/reset_alarm" || url == "/heatwhisper/safeguards/save" ||
         url == "/heatwhisper/safeguards/reset" || url == "/heatwhisper/ota/upload";
}
static bool req_header_value_(AsyncWebServerRequest *request, const char *name, std::string *out) {
  if (request == nullptr || name == nullptr || out == nullptr) return false;
#ifdef USE_ESP32
  auto val = request->get_header(name);
  if (!val.has_value()) return false;
  *out = std::move(val.value());
  return true;
#else
  if (!request->hasHeader(name)) return false;
  *out = request->header(name).c_str();
  return true;
#endif
}
static std::string trim_ascii_(std::string s) {
  size_t b = 0;
  while (b < s.size() && (s[b] == ' ' || s[b] == '\t')) b++;
  size_t e = s.size();
  while (e > b && (s[e - 1] == ' ' || s[e - 1] == '\t')) e--;
  return s.substr(b, e - b);
}
static bool ascii_ieq_(const std::string &a, const std::string &b) {
  if (a.size() != b.size()) return false;
  for (size_t i = 0; i < a.size(); i++) {
    char ca = (a[i] >= 'A' && a[i] <= 'Z') ? (char) (a[i] + 32) : a[i];
    char cb = (b[i] >= 'A' && b[i] <= 'Z') ? (char) (b[i] + 32) : b[i];
    if (ca != cb) return false;
  }
  return true;
}
static std::string strip_default_http_port_(std::string host) {
  if (host.size() > 3 && host.compare(host.size() - 3, 3, ":80") == 0) {
    host.resize(host.size() - 3);
  }
  return host;
}
bool HeatWhisperPickerHandler::check_csrf_(AsyncWebServerRequest *request) const {
  std::string hdr;
  if (!req_header_value_(request, "X-HeatWhisper-Request", &hdr) || trim_ascii_(hdr) != "1") {
    return false;
  }
  std::string origin;
  if (req_header_value_(request, "Origin", &origin)) {
    origin = trim_ascii_(origin);
    if (!origin.empty()) {
      size_t scheme_end = origin.find("://");
      if (scheme_end == std::string::npos || scheme_end == 0) return false;
      std::string scheme = origin.substr(0, scheme_end);
      size_t auth_start = scheme_end + 3;
      size_t path_start = origin.find('/', auth_start);
      std::string authority = (path_start == std::string::npos)
                                  ? origin.substr(auth_start)
                                  : origin.substr(auth_start, path_start - auth_start);
      if (authority.empty()) return false;
      std::string host;
      if (!req_header_value_(request, "Host", &host)) return false;
      host = trim_ascii_(host);
      if (host.empty()) return false;
      if (ascii_ieq_(scheme, "http")) {
        authority = strip_default_http_port_(std::move(authority));
        host = strip_default_http_port_(std::move(host));
      }
      if (!ascii_ieq_(authority, host)) return false;
    }
  }
  std::string sfs;
  if (req_header_value_(request, "Sec-Fetch-Site", &sfs)) {
    sfs = trim_ascii_(sfs);
    if (!sfs.empty() && !ascii_ieq_(sfs, "same-origin") && !ascii_ieq_(sfs, "none")) {
      return false;
    }
  }
  return true;
}
bool HeatWhisperPickerHandler::require_post_access_(AsyncWebServerRequest *request, bool check_claimed) const {
  if (!this->check_csrf_(request)) {
    request->send(403, "text/plain", "forbidden: missing or invalid CSRF header");
    return false;
  }
  if (check_claimed && !this->parent_->api_provisioned()) {
    request->send(403, "text/plain", "unclaimed device: add HeatWhisper in Home Assistant first");
    return false;
  }
  if (!this->parent_->picker_unlocked()) {
    request->send(403, "text/plain", "picker locked: turn ON Unlock Register Picker in Home Assistant");
    return false;
  }
  return true;
}
void HeatWhisperPickerHandler::dispatch_cmd_(AsyncWebServerRequest *request,
                                             std::shared_ptr<PickerCommand> cmd) const {
  if (!this->parent_->dispatch_picker_command(cmd)) {
    request->send(503, "text/plain", "bridge busy");
    return;
  }
  request->send(cmd->http_status, "text/plain", cmd->http_body.c_str());
}
void HeatWhisperPickerHandler::handleRequest(AsyncWebServerRequest *request) {
  if (request->method() == HTTP_POST) {
    std::string url = request_url_(request);
    if (url == "/heatwhisper/ota/upload") {
#ifdef HW_HAS_WEB_OTA
      this->handle_ota_upload_response_(request);
#else
      if (!this->check_csrf_(request)) {
        request->send(403, "text/plain", "forbidden: missing or invalid CSRF header");
        return;
      }
      request->send(404, "text/plain", "web firmware upload is unsupported on this board");
#endif
      return;
    }
    if (url == "/heatwhisper/control/enable") { this->handle_control_enable_(request); return; }
    if (url == "/heatwhisper/control/disable") { this->handle_control_disable_(request); return; }
    if (url == "/heatwhisper/reset_alarm") {
      if (!this->require_post_access_(request, false)) return;
      // Dispatches parent_->request_alarm_reset() on loopTask.
      auto cmd = std::make_shared<PickerCommand>();
      cmd->type = PickerCommand::RESET_ALARM;
      this->dispatch_cmd_(request, std::move(cmd));
      return;
    }
    if (url == "/heatwhisper/registers/mode") { this->handle_mode_save_(request); return; }
    if (url == "/heatwhisper/safeguards/save") { this->handle_safeguards_save_(request); return; }
    if (url == "/heatwhisper/safeguards/reset") { this->handle_safeguard_reset_(request); return; }
    this->handle_save_(request);
    return;
  }
  if (request->hasArg("format") && request->arg("format") == "json") {
    this->send_list_json_(request);
    return;
  }
  this->send_picker_html_(request);
}
void HeatWhisperPickerHandler::send_picker_html_(AsyncWebServerRequest *request) const {
  auto *resp = request->beginResponse(
      200, "text/html; charset=utf-8", HW_PICKER_HTML_GZ, HW_PICKER_HTML_GZ_LEN);
  resp->addHeader("Content-Encoding", "gzip");
  resp->addHeader("Cache-Control", "no-store");
  resp->addHeader("X-Content-Type-Options", "nosniff");
  request->send(resp);
}
static void picker_esc_(std::string &o, const char *s) {
  for (; *s; s++) {
    char c = *s;
    if (c == '"' || c == '\\') { o += '\\'; o += c; }
    else if (c == '\n') o += "\\n";
    else if (c == '\r') o += "\\r";
    else if (c == '\t') o += "\\t";
    else if ((unsigned char) c < 0x20) { char u[8]; snprintf(u, sizeof(u), "\\u%04X", c); o += u; }
    else o += c;
  }
}
struct HeatWhisperPickerHandler::ListJsonCursor {
  explicit ListJsonCursor(const HeatWhisperComponent *parent);
  size_t read(char *out, size_t max_len);
 private:
  void produce_next_();
  const HeatWhisperComponent *parent_;
  PickerSnapshot snap_{};
  const HwModel *am_{nullptr};
  uint16_t n_{0};
  uint16_t idx_{0};
  bool have_model_{false};
  const char *model_{""};
  bool first_row_{true};
  struct SelEntry { uint16_t addr; bool ro; };
  SelEntry sel_sorted_[HW_MAX_SELECTION]{};
  uint16_t sel_n_{0};
  enum Stage : uint8_t { HEADER = 0, ROWS = 1, FOOTER = 2, DONE = 3 } stage_{HEADER};
  std::string pending_;
  size_t pending_off_{0};
};
std::string HeatWhisperPickerHandler::list_json_() const {
  ListJsonCursor cursor(this->parent_);
  std::string out;
  char buf[1024];
  for (;;) {
    size_t got = cursor.read(buf, sizeof(buf));
    if (got == 0) break;
    out.append(buf, got);
  }
  return out;
}
HeatWhisperPickerHandler::ListJsonCursor::ListJsonCursor(const HeatWhisperComponent *parent)
    : parent_(parent) {
  // Snapshotted from loopTask state (active_model(), load_selection);
  // member meta_for keeps the picker and create_entities on the same metadata.
  parent_->snapshot_for_picker(&snap_);
  am_ = snap_.active_model;
  n_ = am_ != nullptr ? am_->meta_n : HW_FALLBACK_META_N;
  have_model_ = snap_.model_known;
  model_ = am_ != nullptr ? am_->name : "";  // frozen active model after a mismatch
  const uint16_t *cur = HW_DEFAULTS;  // effective set mirrors create_entities: saved, else defaults
  uint16_t cn = HW_DEFAULTS_N;
  bool has_saved = snap_.has_saved_sel;
  if (has_saved) { cur = snap_.saved_sel.addrs; cn = snap_.saved_sel.count; }
  bool force_ro = (snap_.security_mode != SecurityMode::CONTROL);
  uint16_t lim = std::min<uint16_t>(cn, HW_MAX_SELECTION);
  for (uint16_t c = 0; c < lim; c++) {
    sel_sorted_[sel_n_++] = {cur[c], !has_saved || force_ro || snap_.saved_sel.is_ro(c)};
  }
  std::sort(sel_sorted_, sel_sorted_ + sel_n_,
            [](const SelEntry &a, const SelEntry &b) { return a.addr < b.addr; });
  pending_.reserve(512);
}
size_t HeatWhisperPickerHandler::ListJsonCursor::read(char *out, size_t max_len) {
  size_t written = 0;
  while (written < max_len) {
    if (pending_off_ >= pending_.size()) {
      if (stage_ == DONE) break;
      pending_.clear();
      pending_off_ = 0;
      produce_next_();
      if (pending_.empty()) continue;
    }
    size_t avail = pending_.size() - pending_off_;
    size_t take = std::min(avail, max_len - written);
    memcpy(out + written, pending_.data() + pending_off_, take);
    pending_off_ += take;
    written += take;
  }
  return written;
}
void HeatWhisperPickerHandler::ListJsonCursor::produce_next_() {
  if (stage_ == HEADER) {
    pending_ += "{\"model\":";
    if (have_model_) {
      pending_ += '"';
      picker_esc_(pending_, model_);
      pending_ += '"';
    } else {
      pending_ += "null";  // waiting for pump announcement; page renders the notice
    }
    pending_ += ",\"addrs\":[";
    stage_ = ROWS;
    return;
  }
  if (stage_ == ROWS) {
    static const char *KINDS[] = {"sensor", "number", "switch", "select"};
    char num[48];
    while (idx_ < n_) {
      uint16_t addr = am_ != nullptr ? HW_META_POOL[am_->meta_idx[idx_]].addr : HW_FALLBACK_META[idx_].addr;
      idx_++;
      const HwMeta *meta = parent_->meta_for(addr);
      if (meta == nullptr) continue;
      const char *title = base_name_for(addr);  // HA-identical display names (Task 3 override table)
      if (title == nullptr) title = HW_STRINGS[meta->title_idx];
      if (title == nullptr) continue;
      int8_t hkind = meta->hint_kind;
      HwTier tier = safety::effective_tier(addr, meta->rw);
      bool uncl = safety::is_unclamped(addr, meta->rw, meta->min, meta->max, hkind);
      uint8_t kind = safety::resolve_kind(addr, meta->rw, hkind, false);
      if (addr < 20000 && kind != 0) kind = 0;  // 1xxxx range: queue_write drops writes, offer read-only
      auto it = std::lower_bound(sel_sorted_, sel_sorted_ + sel_n_, addr,
                                 [](const SelEntry &e, uint16_t a) { return e.addr < a; });
      bool en = (it != sel_sorted_ + sel_n_ && it->addr == addr);
      bool ro = (tier == HW_TIER_RO) || (en ? it->ro : uncl);
      if (!first_row_) pending_ += ',';
      first_row_ = false;
      snprintf(num, sizeof(num), "%u", addr);
      pending_ += "{\"a\":";
      pending_ += num;
      pending_ += ",\"t\":\"";
      picker_esc_(pending_, title);
      pending_ += "\",\"u\":\"";
      picker_esc_(pending_, HW_STRINGS[meta->unit_idx]);
      pending_ += "\",\"kind\":\"";
      pending_ += KINDS[kind > 3 ? 0 : kind];
      pending_ += "\",\"en\":";
      pending_ += en ? '1' : '0';
      pending_ += ",\"tier\":";
      pending_ += (char)('0' + (uint8_t) tier);
      if (ro) pending_ += ",\"ro\":1";
      if (uncl) pending_ += ",\"uncl\":1";
      if (meta->min != 0 || meta->max != 0) {
        snprintf(num, sizeof(num), ",\"min\":%ld,\"max\":%ld", (long) meta->min, (long) meta->max);
        pending_ += num;
      }
      if (meta->factor != 0 && meta->factor != 1) {
        snprintf(num, sizeof(num), ",\"f\":%d", (int) meta->factor);
        pending_ += num;
      }
      if (kind == 3) {
        const char *opts = HW_STRINGS[meta->opts_idx];
        if (opts == nullptr) opts = "";
        pending_ += ",\"opts\":\"";
        picker_esc_(pending_, opts);
        pending_ += '"';
      }
      const HwSafeguardTemplate *tmpl = safeguard_template_for(addr);
      if (tmpl != nullptr) {
        snprintf(num, sizeof(num), ",\"sg_template\":%ld", (long) tmpl->fallback_raw);
        pending_ += num;
      }
      const PickerSafeguardSnapshot *sg = nullptr;
      for (uint16_t si = 0; si < snap_.safeguard_count; si++) {
        if (snap_.safeguards[si].addr == addr) {
          sg = &snap_.safeguards[si];
          break;
        }
      }
      if (sg != nullptr) {
        pending_ += ",\"sg\":{\"fallback\":";
        snprintf(num, sizeof(num), "%ld", (long) sg->fallback_raw);
        pending_ += num;
        pending_ += ",\"timeout\":";
        snprintf(num, sizeof(num), "%lu", (unsigned long) sg->timeout_sec);
        pending_ += num;
        pending_ += ",\"active\":";
        pending_ += sg->active ? '1' : '0';
        pending_ += ",\"state\":\"";
        picker_esc_(pending_, safeguard_status_text(sg->phase, sg->restore,
                                                     sg->reset_available, sg->persist_failed));
        pending_ += "\",\"remaining\":";
        snprintf(num, sizeof(num), "%lu", (unsigned long) sg->remaining_sec);
        pending_ += num;
        pending_ += ",\"latched\":";
        pending_ += sg->latched ? '1' : '0';
        pending_ += ",\"reset\":";
        pending_ += sg->reset_available ? '1' : '0';
        pending_ += ",\"persist_failed\":";
        pending_ += sg->persist_failed ? '1' : '0';
        pending_ += '}';
      }
      pending_ += '}';
      return;
    }
    stage_ = FOOTER;
  }
  if (stage_ == FOOTER) {
    pending_ += "],\"proto\":\"nibe\",\"models\":[";
    bool first_model = true;
    for (uint8_t m = 0; m < HW_MODELS_N; m++) {
      if (!HW_MODELS[m].stable && !snap_.experimental_models) continue;
      if (!first_model) pending_ += ',';
      first_model = false;
      pending_ += "{\"m\":\"";
      picker_esc_(pending_, HW_MODELS[m].name);
      pending_ += "\"}";
    }
    pending_ += "],\"runtime\":{\"mode\":\"nibe\",\"model\":\"";
    picker_esc_(pending_, model_);
    pending_ += "\"},\"reboot_required\":"; pending_ += snap_.model_reboot_required ? '1' : '0';
    pending_ += ",\"modbus40_seen\":"; pending_ += snap_.modbus40_seen ? '1' : '0';
    pending_ += ",\"experimental_models\":"; pending_ += snap_.experimental_models ? '1' : '0';
    pending_ += ",\"security_mode\":\""; pending_ += HeatWhisperComponent::security_mode_to_text_(snap_.security_mode);
    pending_ += "\",\"picker_unlocked\":"; pending_ += snap_.picker_unlocked ? '1' : '0';
    pending_ += ",\"control_pending_reboot\":"; pending_ += snap_.control_pending_reboot ? '1' : '0';
    pending_ += ",\"fw_version\":\""; picker_esc_(pending_, HW_FW_VERSION);
    pending_ += "\",\"bus_healthy\":"; pending_ += snap_.bus_healthy ? '1' : '0';
    pending_ += ",\"write_status\":\""; picker_esc_(pending_, HeatWhisperComponent::write_status_to_text_(snap_.write_status));
    pending_ += "\",\"ota_upload_supported\":"; pending_ += snap_.ota_upload_supported ? '1' : '0';
    pending_ += ",\"ota_upload_unlocked\":"; pending_ += snap_.ota_upload_unlocked ? '1' : '0';
    pending_ += '}';
    stage_ = DONE;
  }
}
void HeatWhisperPickerHandler::send_list_json_(AsyncWebServerRequest *request) const {
#ifdef USE_ESP32
  httpd_resp_set_status(*request, HTTPD_200);
  httpd_resp_set_type(*request, "application/json");
  httpd_resp_set_hdr(*request, "Cache-Control", "no-store");
  httpd_resp_set_hdr(*request, "X-Content-Type-Options", "nosniff");
  auto cursor = std::make_unique<ListJsonCursor>(this->parent_);
  static constexpr size_t kChunkSize = 1536;
  std::unique_ptr<char[]> chunk(new char[kChunkSize]);
  for (;;) {
    size_t got = cursor->read(chunk.get(), kChunkSize);
    if (got == 0) break;
    if (httpd_resp_send_chunk(*request, chunk.get(), (ssize_t) got) != ESP_OK) return;
  }
  httpd_resp_send_chunk(*request, nullptr, 0);
#else
  auto cursor = std::make_shared<ListJsonCursor>(this->parent_);
  auto *resp = request->beginChunkedResponse(
      "application/json",
      [cursor](uint8_t *buffer, size_t max_len, size_t /*index*/) -> size_t {
        return cursor->read(reinterpret_cast<char *>(buffer), max_len);
      });
  resp->addHeader("Cache-Control", "no-store");
  resp->addHeader("X-Content-Type-Options", "nosniff");
  request->send(resp);
#endif
}
void HeatWhisperPickerHandler::handle_control_enable_(AsyncWebServerRequest *request) {
  if (!this->require_post_access_(request, true)) return;
  if (!this->parent_->model_known()) {
    request->send(409, "text/plain", "unknown model: control enable locked");
    return;
  }
  std::string model = request_arg_(request, "model");
  std::string protocol = request_arg_(request, "protocol");
  std::string firmware = request_arg_(request, "firmware");
  std::string preset = request_arg_(request, "preset");
  if (!preset.empty() && preset != "optimizer") {
    request->send(400, "text/plain", "unknown preset (expected empty or 'optimizer')");
    return;
  }
  uint8_t selected_protocol = protocol == "0" ? 0 : protocol == "1" ? 1 : 2;
  if (model.empty() || firmware.empty() || selected_protocol != 0) {
    request->send(400, "text/plain",
                  "model, protocol=0, and exact firmware confirmation required");
    return;
  }
  auto cmd = std::make_shared<PickerCommand>();
  cmd->type = PickerCommand::ENABLE_CONTROL;
  cmd->model = std::move(model);
  cmd->protocol = selected_protocol;
  cmd->firmware = std::move(firmware);
  cmd->preset = std::move(preset);
  this->dispatch_cmd_(request, std::move(cmd));
}
void HeatWhisperPickerHandler::handle_control_disable_(AsyncWebServerRequest *request) {
  if (!this->require_post_access_(request, true)) return;
  auto cmd = std::make_shared<PickerCommand>();
  cmd->type = PickerCommand::DISABLE_CONTROL;
  this->dispatch_cmd_(request, std::move(cmd));
}
void HeatWhisperPickerHandler::handle_save_(AsyncWebServerRequest *request) {
  if (!this->require_post_access_(request, true)) return;
  if (this->parent_->model_reboot_required()) {
    request->send(409, "text/plain", "model changed: reboot required before saving selection");
    return;
  }
  if (!this->parent_->model_known()) {
    request->send(409, "text/plain", "unknown model: selection locked; set protocol and model in YAML and flash");
    return;
  }
  std::string s = request_arg_(request, "addrs");
  auto cmd = std::make_shared<PickerCommand>();
  cmd->type = PickerCommand::SAVE_SELECTION;
  std::string bad;
  // parse_selection_csv handles dupe elimination before checking the HW_MAX_SELECTION cap.
  auto err = safety::parse_selection_csv(
      s, [this](uint16_t a) { return this->parent_->meta_for(a) != nullptr; },
      cmd->addrs, &cmd->ro_mask, &cmd->count, HW_MAX_SELECTION, &bad);
  if (err != safety::SelectionParseError::OK) {
    if (err == safety::SelectionParseError::TOO_MANY) {
      char m[32];
      snprintf(m, sizeof(m), "too many (max %u)", HW_MAX_SELECTION);
      request->send(400, "text/plain", m);
    } else {
      std::string msg = err == safety::SelectionParseError::BAD_TOKEN ? ("bad addr '" + bad + "'")
                                                                      : ("unknown register " + bad);
      request->send(400, "text/plain", msg.c_str());
    }
    return;
  }
  this->dispatch_cmd_(request, std::move(cmd));
}
void HeatWhisperPickerHandler::handle_mode_save_(AsyncWebServerRequest *request) {
  if (!this->require_post_access_(request, true)) return;
  if (!this->parent_->model_known()) {
    request->send(409, "text/plain", "unknown model: mode change locked; set protocol and model in YAML and flash");
    return;
  }
  auto cmd = std::make_shared<PickerCommand>();
  cmd->type = PickerCommand::SAVE_MODE;
  cmd->mode = request_arg_(request, "mode");
  cmd->model = request_arg_(request, "model");
  this->dispatch_cmd_(request, std::move(cmd));
}
void HeatWhisperPickerHandler::handle_safeguards_save_(AsyncWebServerRequest *request) {
  if (!this->require_post_access_(request, true)) return;
  if (!request->hasArg("safeguards")) {
    request->send(400, "text/plain", "missing safeguards");
    return;
  }
  std::string csv = request_arg_(request, "safeguards");
  bool non_empty = false;
  for (char c : csv) {
    if (c != ',') {
      non_empty = true;
      break;
    }
  }
  if (non_empty) {
    if (this->parent_->model_reboot_required()) {
      request->send(409, "text/plain", "model changed: reboot required before saving safeguards");
      return;
    }
    if (!this->parent_->model_known()) {
      request->send(409, "text/plain", "unknown model: safeguards locked; set protocol and model in YAML and flash");
      return;
    }
  }
  auto cmd = std::make_shared<PickerCommand>();
  cmd->type = PickerCommand::SAVE_SAFEGUARDS;
  std::string bad;
  auto err = parse_safeguards_csv(
      csv,
      [this](uint16_t a) { return this->parent_->meta_for(a) != nullptr; },
      cmd->safeguards, &cmd->safeguard_count, kMaxSelectionSlots, &bad);
  if (err != SafeguardParseError::OK) {
    if (err == SafeguardParseError::TOO_MANY) {
      char m[32];
      snprintf(m, sizeof(m), "too many (max %u)", kMaxSelectionSlots);
      request->send(400, "text/plain", m);
    } else {
      std::string msg =
          err == SafeguardParseError::DUPLICATE_ADDR ? ("duplicate register " + bad)
          : err == SafeguardParseError::UNKNOWN_ADDR ? ("unknown register " + bad)
                                                     : ("bad safeguard '" + bad + "'");
      request->send(400, "text/plain", msg.c_str());
    }
    return;
  }
  this->dispatch_cmd_(request, std::move(cmd));
}
void HeatWhisperPickerHandler::handle_safeguard_reset_(AsyncWebServerRequest *request) {
  if (!this->require_post_access_(request, true)) return;
  std::string s = request_arg_(request, "addr");
  uint32_t v = 0;
  bool ok = !s.empty() && s.size() <= 5;
  for (char c : s) {
    if (c < '0' || c > '9') {
      ok = false;
      break;
    }
    v = v * 10 + static_cast<uint32_t>(c - '0');
  }
  if (!ok || v == 0 || v > 65535) {
    request->send(400, "text/plain", "bad addr");
    return;
  }
  auto cmd = std::make_shared<PickerCommand>();
  cmd->type = PickerCommand::RESET_SAFEGUARD;
  cmd->safeguard_addr = static_cast<uint16_t>(v);
  this->dispatch_cmd_(request, std::move(cmd));
}
#endif  // USE_NETWORK && !USE_ZEPHYR
}  // namespace heatwhisper
}  // namespace esphome
